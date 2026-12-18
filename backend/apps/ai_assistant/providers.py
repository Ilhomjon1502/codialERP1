"""LLM provayderlari (CLAUDE.md 13): AI_PROVIDER=gemini|anthropic|openai. Hammasi bitta `complete(system, user) -> str` (JSON matn).
Kalit faqat `deploy/.env` da (AI_API_KEY), so'rov URL'iga qo'shilmaydi — sarlavhada yuboriladi."""

import base64
import json
import threading
import time
import urllib.error
import urllib.request

from django.conf import settings

DEFAULT_MODELS = {"gemini": "gemini-3.5-flash-lite", "anthropic": "claude-sonnet-5-5", "openai": "gpt-4.1-mini"}
DEFAULT_FALLBACKS = {"gemini": ["gemini-3.1-flash-lite", "gemini-flash-lite-latest", "gemini-3.7-flash"]}  # lite — ~2 s, bepul tarifda kam band
STRONG_MODELS = {"gemini": ["gemini-3.7-flash", "gemini-3.8-flash"]}  # birinchi SQL xato chiqsa — kuchliroq model (sekinroq)


class ProviderError(Exception):
    pass


def configured():
    return bool(settings.AI_API_KEY) and settings.AI_PROVIDER in DEFAULT_MODELS


def model_name():
    return settings.AI_MODEL or DEFAULT_MODELS.get(settings.AI_PROVIDER, "")


def model_chain(strong=False):
    """Asosiy model + zaxira modellar (AI_MODEL_FALLBACKS): asosiysi band yoki yopilgan bo'lsa navbatdagisi ishlatiladi."""
    fallbacks = settings.AI_MODEL_FALLBACKS if settings.AI_MODEL_FALLBACKS is not None else DEFAULT_FALLBACKS.get(settings.AI_PROVIDER, [])
    out = []
    first = (settings.AI_MODEL_STRONG or STRONG_MODELS.get(settings.AI_PROVIDER, [])) if strong else []
    for m in [*first, model_name(), *fallbacks]:
        if m and m not in out:
            out.append(m)
    now = time.monotonic()
    up = [m for m in out if _down.get(m, 0) <= now]
    return up or out


_down = {}  # model → shu vaqtgacha (monotonic) o'tkazib yuboriladi: javob bermagan model har so'rovni kuttirmasin
DOWN_S = 300
STRONG_TIMEOUT_S = 12  # kuchli (o'ylaydigan) model odatda ~5 s; 2026-10-25 da 60 s javobsiz qolgan


class Unavailable(ProviderError):
    """Model band (5xx), javob kechikdi yoki model yopilgan (404) — keyingi modelni sinash mumkin."""


class QuotaExceeded(Unavailable):
    """Model limiti tugadi (429). Bepul tarifda limit HAR MODELGA alohida — keyingi modelda limit bor bo'lishi mumkin. `daily` — kunlik limit, `retry_s` — Google aytgan kutish."""

    def __init__(self, message, daily=False, retry_s=0):
        super().__init__(message)
        self.daily, self.retry_s = daily, retry_s


def _quota_error(raw):
    """429 javobidan limit turi va kutish vaqtini ajratadi (xabar o'zbekcha, Bosh menejer sababini tushunsin)."""
    daily, retry = False, 0
    try:
        details = json.loads(raw)["error"].get("details", [])
        daily = any("PerDay" in v.get("quotaId", "") for d in details if "QuotaFailure" in d.get("@type", "") for v in d.get("violations", []))
        retry = int(float(next((d.get("retryDelay", "0s") for d in details if "RetryInfo" in d.get("@type", "")), "0s").rstrip("s")))
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    if retry >= 3600:
        when = f"~{round(retry / 3600)} soatdan keyin tiklanadi"
    elif retry:
        when = f"~{max(1, round(retry / 60))} daqiqadan keyin tiklanadi"
    else:
        when = "birozdan keyin qayta urinib ko'ring"
    return QuotaExceeded(f"AI xizmati limiti tugadi (429{', kunlik' if daily else ''}): {when}", daily=daily, retry_s=retry)


_state = threading.local()


def used_usage():
    """Oxirgi muvaffaqiyatli so'rovning token sarfi: {"in": kirish, "out": chiqish (fikrlash tokenlari bilan)} — to'lov shu bo'yicha hisoblanadi."""
    return dict(getattr(_state, "usage", None) or {})


def used_model():
    return getattr(_state, "model", "") or model_name()


BUSY = (500, 502, 503, 504)


def _post(url, headers, body, timeout, retries=0):
    """5xx, kechikish yoki 404 — Unavailable (complete() keyingi modelga o'tadi)."""
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **headers}, method="POST")
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            raw = e.read().decode(errors="replace")
            detail = raw[:300]
            if e.code in BUSY and attempt < retries:
                time.sleep(2)
                continue
            if e.code in BUSY:
                raise Unavailable("AI xizmati hozir band (Google serverlari). Bir-ikki daqiqadan keyin qayta urinib ko'ring") from None
            if e.code == 404:
                raise Unavailable("AI modeli mavjud emas. Serverda deploy/set-ai.sh ni qayta ishga tushiring yoki .env dagi AI_MODEL ni yangilang") from None
            if e.code == 429:
                raise _quota_error(raw) from None
            if e.code in (401, 403):
                raise ProviderError("AI kaliti qabul qilinmadi. Serverda deploy/set-ai.sh bilan kalitni qayta kiriting") from None
            raise ProviderError(f"AI xizmati xatosi {e.code}: {detail}") from None
        except TimeoutError:
            raise Unavailable(f"AI {timeout:g} soniyada javob bermadi") from None
        except urllib.error.URLError as e:
            if isinstance(e.reason, TimeoutError):
                raise Unavailable(f"AI {timeout:g} soniyada javob bermadi") from None
            raise ProviderError(f"AI xizmatiga ulanib bo'lmadi: {e.reason}") from None


def _gemini(system, user, model, timeout, thinking=True, audio=None, attachment=None):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    config = {"temperature": 0, "responseMimeType": "application/json"}
    if settings.AI_THINKING and thinking:
        config["thinkingConfig"] = {"thinkingLevel": settings.AI_THINKING}  # «low» — SQL uchun yetarli va 3–4 barobar tez
    parts = [{"text": user}]
    media = attachment or audio
    if media:  # (bytes, mime) — rasm, PDF yoki ovozli xabar
        parts.append({"inline_data": {"mime_type": media[1], "data": base64.b64encode(media[0]).decode()}})
    try:
        data = _post(url, {"x-goog-api-key": settings.AI_API_KEY}, {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": config,
        }, timeout)
    except ProviderError as e:
        if thinking and "thinkingConfig" in config and " 400:" in str(e):  # model bu sozlamani qo'llamasa — sozlamasiz
            return _gemini(system, user, model, timeout, thinking=False, audio=audio, attachment=attachment)
        raise
    try:
        text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"] if not p.get("thought"))
        u = data.get("usageMetadata") or {}
        _state.usage = {"in": int(u.get("promptTokenCount", 0)), "out": int(u.get("candidatesTokenCount", 0)) + int(u.get("thoughtsTokenCount", 0))}
        return text
    except (KeyError, IndexError):
        raise ProviderError("AI javob bermadi (bo'sh javob)") from None


def _anthropic(system, user, model, timeout):
    data = _post("https://api.anthropic.com/v1/messages", {"x-api-key": settings.AI_API_KEY, "anthropic-version": "2023-06-01"}, {
        "model": model, "max_tokens": 2000, "temperature": 0, "system": system,
        "messages": [{"role": "user", "content": user}],
    }, timeout)
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


def _openai(system, user, model, timeout):
    data = _post("https://api.openai.com/v1/chat/completions", {"Authorization": f"Bearer {settings.AI_API_KEY}"}, {
        "model": model, "temperature": 0, "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }, timeout)
    return data["choices"][0]["message"]["content"]


PROVIDERS = {"gemini": _gemini, "anthropic": _anthropic, "openai": _openai}


def complete(system, user, strong=False, audio=None, attachment=None, timeout=None, model=None):
    """audio/attachment=(bytes, mime) — faqat Gemini; timeout — har model uchun (bot jarayonida uzunroq bo'lishi mumkin).
    model — aniq model (masalan qo'ng'iroq tahlili uchun kuchliroq): birinchi shu, keyin odatdagi zaxiralar; STRONG_TIMEOUT_S cheklovi qo'llanmaydi."""
    if not configured():
        raise ProviderError("AI yordamchi hali sozlanmagan: serverda deploy/set-ai.sh bilan API kalitini kiriting")
    media = attachment or audio
    if media and settings.AI_PROVIDER != "gemini":
        raise ProviderError("Fayl va ovozli xabarlarni faqat Gemini tushunadi — yozma yuboring")
    _state.model, _state.usage = "", {}
    deadline = time.monotonic() + (timeout * 2 if timeout else settings.AI_TOTAL_TIMEOUT_S)
    err = None
    chain = model_chain(strong)
    if model:
        chain = [model, *(m for m in chain if m != model)]
    for name in chain:
        left = deadline - time.monotonic()
        if left < 3:  # sahifa kutib qolmasin (gunicorn 60 s)
            break
        per = min(timeout or settings.AI_HTTP_TIMEOUT_S, left)
        if strong and not model and name in (settings.AI_MODEL_STRONG or STRONG_MODELS.get(settings.AI_PROVIDER, [])):
            per = min(per, STRONG_TIMEOUT_S)
        try:
            extra = {"audio": audio, "attachment": attachment} if media else {}
            text = PROVIDERS[settings.AI_PROVIDER](system, user, name, per, **extra)
            _state.model = name
            return text
        except Unavailable as e:
            err = e
            _down[name] = time.monotonic() + (max(DOWN_S, min(e.retry_s, 1800)) if isinstance(e, QuotaExceeded) else DOWN_S)
    raise err or Unavailable("AI javob bermadi")


def complete_json(system, user, strong=False, audio=None, attachment=None, timeout=None, model=None):
    text = complete(system, user, strong, audio=audio, attachment=attachment, timeout=timeout, model=model).strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    try:
        start, end = text.index("{"), text.rindex("}") + 1
        return json.loads(text[start:end])
    except ValueError:
        raise ProviderError("AI javobi JSON emas") from None
