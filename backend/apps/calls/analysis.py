"""Qo'ng'iroqlarning AI tahlili (buyurtmachi so'rovi 2026-12-17): maqsad → transkript → sotuv bo'lsa 100 ballik rubrika (docs/sales_ai/04).

Oqim: yozuvi to'liq yuklangan, gaplashilgan qo'ng'iroq → `pending()` → `analyze()` (Gemini: audio → JSON) → `normalize()` (server tekshiruvi:
ruxsat etilgan qiymatlar, ballni o'zi qayta hisoblaydi, iqtiboslarni transkript bilan solishtiradi) → `CallAnalysis`. Natijani 19:00 da `coach.py` yuboradi.
Yuklash so'rovida LLM chaqirilmaydi: `python manage.py call_coach --analyze` (cron har 5 daqiqada).

Maxfiylik: Gemini'ga audio va ERP'dan faqat umumiy kontekst ketadi (lid holati, kurs, nechanchi bog'lanish) — talaba ismi, qarz, telefon raqami emas.
Ball — murabbiylik signali, xodimni jazolash uchun yakka dalil emas (rubrikaning o'zida yozilgan); hozircha faqat Bosh menejer va Asoschiga boradi.
"""

import datetime
import difflib
import logging
import re

from django.conf import settings
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from apps.ai_assistant import providers

from . import operator
from .models import CallAnalysis, CallRecord
from .rec_watch import shortfall

log = logging.getLogger(__name__)

RUBRIC_VERSION = "1"
PROMPT_VERSION = "1"
SETTLE = datetime.timedelta(minutes=2)             # yozuv yuklangach biroz kutamiz
INCOMPLETE_WAIT = datetime.timedelta(minutes=30)   # yozuv suhbatdan qisqa: to'liq fayl kelishini kutamiz (ig_audio.py bilan bir xil qoida)
WINDOW = datetime.timedelta(days=3)                # shundan eski yozuvlar tahlil qilinmaydi
RETRY_AFTER = datetime.timedelta(minutes=10)
STALE_AFTER = datetime.timedelta(minutes=15)       # «tahlil qilinmoqda» shundan uzoq tursa — jarayon o'lgan (qayta ishga tushish), qayta olinadi
MAX_ATTEMPTS = 3
MAX_AUDIO_BYTES = 18 * 1024 * 1024                 # Gemini inline_data cheklovi (so'rov ~20 MB)
MIN_AVAILABLE = 50                                 # baholash mumkin bo'lgan mezonlar yig'indisi shundan kam bo'lsa — umumiy ball ko'rsatilmaydi
TIMEOUT_S = 150

# key: (nomi, maksimal ball) — docs/sales_ai/04_codial_ai_agent_rubrikasi.md, jami 100
CRITERIA = {
    "rapport": ("Muloqotni boshlash va rapport", 10),
    "control": ("Suhbatni boshqarish va tashabbus", 10),
    "needs": ("Ehtiyojni aniqlash va tinglash", 20),
    "decision_maker": ("Qaror qabul qiluvchi va ishtirokchilar", 10),
    "value": ("Taklifning mosligi va qiymat", 15),
    "objection": ("E'tirozni qayta ishlash", 15),
    "next_step": ("Aniq keyingi qadam va kelishuv", 15),
    "culture": ("Nutq madaniyati va ishonchlilik", 5),
}
STATUSES = ("found", "partial", "missing", "not_assessable")
PURPOSES = {
    "sales_new": "Yangi mijoz so'rovi (sotuv)",
    "sales_followup": "Lidga qayta qo'ng'iroq (sotuv)",
    "demo_confirm": "Sinov darsini tasdiqlash (sotuv)",
    "existing_student": "Mavjud o'quvchi (to'lov, dars, shikoyat)",
    "parent_progress": "Ota-ona bilan o'zlashtirish haqida",
    "other": "Boshqa (noto'g'ri raqam, xizmat, shaxsiy)",
}
SALES = ("sales_new", "sales_followup", "demo_confirm")
LABELS = {"found": "✅", "partial": "🟡", "missing": "❌", "not_assessable": "▫️"}

SYSTEM = """Sen Codial o'quv markazi (Farg'ona, IT kurslar) qabul bo'limi qo'ng'iroqlarini tahlil qiluvchi sotuv murabbiysisan.
Audio — Codial administratori va mijoz (o'quvchi yoki ota-ona) suhbati; ikkala ovoz bir yozuvda. Til: o'zbek (ba'zan ruscha so'zlar aralash).

Qoidalar:
1. Faqat audioda eshitilgan narsaga tayan. Uydirma yozma. Ohang, mimika va eshitilmagan narsa haqida xulosa qilma.
2. Avval qo'ng'iroq maqsadini aniqla (purpose): sales_new (yangi mijoz kurs/narx/jadval haqida so'raydi), sales_followup (administrator lidga qayta qo'ng'iroq qiladi),
   demo_confirm (sinov darsini tasdiqlash), existing_student (mavjud o'quvchi: to'lov, dars vaqti, shikoyat), parent_progress (ota-ona bilan o'zlashtirish), other.
   ERP ko'rsatmasi faqat taxmin; suhbat unga zid bo'lsa, suhbatga ishon.
3. is_sales — purpose sales_new, sales_followup yoki demo_confirm bo'lsa true, aks holda false. is_sales=false bo'lsa criteria bo'sh ro'yxat bo'lsin.
4. Sotuv qo'ng'irog'ini 8 mezon bo'yicha baho: rapport (10), control (10), needs (20), decision_maker (10), value (15), objection (15), next_step (15), culture (5).
   Har mezon: status — found (aniq dalil bor), partial (urinish bor, yetarli emas), missing (yozuv to'liq va aniq, lekin xatti-harakat kuzatilmadi),
   not_assessable (yozuv noaniq/qisqa yoki mezon bu suhbatga taalluqli emas, masalan e'tiroz bo'lmagan). score — 0 dan mezon ballgacha butun son.
   Sotuv bo'lmagani uchun ball kamaytirma. E'tiroz bo'lmasa objection = not_assessable.
5. evidence — qisqa iqtiboslar: quote (transkriptdagi so'zlarning aynan o'zi, ≤120 belgi) va t (soniya). Iqtibos topolmasang, evidence bo'sh bo'lsin.
6. red_flags: mijozni kamsitish/bosim; tasdiqlanmagan kafolat, chegirma yoki joy tugashi; narx/shartni yashirish yoki noto'g'ri aytish; mijozning «yo'q»ini e'tiborsiz qoldirish;
   maxfiy ma'lumotni oshkor qilish. Niyatni taxmin qilma, faqat iqtibos + t bilan ko'rsat.
7. feedback (administratorga, hurmat bilan, o'zbekcha): strength — bitta aniq yaxshi xatti-harakat (iqtibos bilan); improvement — bitta eng muhim o'zgarish
   (umumiy «yaxshiroq gapiring» emas); suggested_phrase — vaziyatga mos, administrator aytishi mumkin bo'lgan tayyor jumla. is_sales=false bo'lsa feedback maydonlari bo'sh.
8. agent_name_heard — Codial xodimi o'zini tanishtirgan yoki mijoz murojaat qilgan ISM (mijozning o'z ismi emas). Xodimlar: {STAFF}. Aniq eshitilmasa — bo'sh qator.
9. transcript — to'liq transkript: [{"t": soniya, "who": "admin" | "client", "text": "..."}], eshitilgan tilda (o'zbek lotin yozuvida; ruscha so'zlar ruscha qolsin).
   Aniq eshitilmagan joyni «[?]» deb belgila.
10. coverage — yozuv suhbatni to'liq qamrasa «full», boshi/oxiri/o'rtasi yo'q yoki juda sifatsiz bo'lsa «partial».

Faqat JSON qaytar:
{"purpose": "...", "purpose_reason": "1 jumla", "is_sales": true, "coverage": "full", "agent_name_heard": "", "summary": "2-3 jumla: kim, nima so'radi, nima kelishildi",
 "transcript": [{"t": 0, "who": "admin", "text": ""}],
 "criteria": [{"key": "needs", "status": "partial", "score": 12, "evidence": [{"quote": "", "t": 42}], "reason": "1 jumla"}],
 "red_flags": [{"label": "", "quote": "", "t": 0}],
 "objections": [{"label": "price|think|not_needed|no_money|competitor|trust|not_today|discount|other", "quote": "", "handled": "found|partial|missing"}],
 "next_step": {"agreed": false, "description": ""},
 "feedback": {"strength": "", "improvement": "", "suggested_phrase": ""},
 "uncertainties": []}"""


def erp_hint(call):
    """ERP ko'rsatmasi: raqam bazada kim ekani — ism, qarz va telefonsiz."""
    parts = []
    if call.lead_id:
        lead = call.lead
        n = CallRecord.objects.filter(branch_id=call.branch_id, phone=call.phone, started_at__lte=call.started_at).count() if call.phone else 1
        parts.append(f"raqam LID: holati «{lead.get_status_display()}», kurs «{lead.course.name}», manba «{lead.source.name}», {n}-marta bog'lanish")
    elif call.student_id or call.parent_id:
        parts.append("raqam bazadagi O'QUVCHI yoki uning VASIYSI (shartnomali yoki sobiq)")
    else:
        parts.append("raqam bazada YO'Q (yangi raqam)" + (" — birinchi qo'ng'iroq" if call.is_first else ""))
    return "; ".join(parts)


def staff_names(branch_id):
    from apps.accounts.models import User

    users = User.objects.filter(role__code__in=operator.ROLES, employment_status=User.Employment.ACTIVE, is_active=True, branches=branch_id)
    return sorted({p for u in users for p in u.full_name.split() if len(p) > 2})


def pending(now=None, limit=5):
    """Tahlil qilinadigan qo'ng'iroqlar: gaplashilgan, yozuvi to'liq yuklangan, hali tahlil qilinmagan (yoki xato bo'lib qayta urinish vaqti kelgan)."""
    now = now or timezone.now()
    done = CallAnalysis.objects.filter(call=OuterRef("pk"), rubric_version=RUBRIC_VERSION)
    S = CallAnalysis.State
    busy = done.filter(Q(result__attempts__gte=MAX_ATTEMPTS) | Q(status__in=(S.DONE, S.SKIPPED, S.QUEUED)) | Q(status=S.PROCESSING, started_at__gt=now - STALE_AFTER)
                       | Q(status=S.FAILED, finished_at__gt=now - RETRY_AFTER))
    qs = (CallRecord.objects.filter(direction__in=(CallRecord.Direction.INCOMING, CallRecord.Direction.OUTGOING), duration__gte=settings.CALL_COACH_MIN_SECONDS,
                                    audio_size__gte=1024, audio_at__gte=now - WINDOW, audio_at__lte=now - SETTLE)
          .exclude(audio="").exclude(Exists(busy)).order_by("audio_at"))
    out = []
    for call in qs[: limit * 4]:
        ended = call.started_at + datetime.timedelta(seconds=call.duration)
        if call.audio_duration + shortfall(call.duration) < call.duration and ended > now - INCOMPLETE_WAIT:
            continue  # to'liq fayl kelishini kutamiz
        out.append(call)
        if len(out) >= limit:
            break
    return out


def _norm(text):
    text = (text or "").lower().replace("’", "'").replace("`", "'").replace("ʻ", "'").replace("ʼ", "'")
    return " ".join(re.sub(r"[^\w']+", " ", text).split())


def quote_ok(quote, transcript_norm):
    """Iqtibos transkriptda borligi: aynan yoki so'zlarining ≥85% si transkriptda (transkripsiya/qayta yozish farqlari uchun)."""
    q = _norm(quote)
    if not q:
        return False
    if q in transcript_norm:
        return True
    words = q.split()
    if len(words) < 3:
        return False
    have = set(transcript_norm.split())
    return sum(w in have for w in words) / len(words) >= 0.85


def _int(v, lo, hi, default=0):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def _text(v, n):
    return str(v or "").strip()[:n]


def transcript_text(segments):
    lines = []
    for s in segments if isinstance(segments, list) else []:
        if not isinstance(s, dict) or not _text(s.get("text"), 1):
            continue
        t = _int(s.get("t"), 0, 86400)
        who = "Mijoz" if str(s.get("who")).lower().startswith("c") else "Xodim"
        lines.append(f"[{t // 60}:{t % 60:02d}] {who}: {_text(s['text'], 600)}")
    return "\n".join(lines)


def normalize(raw, call):
    """Model javobini tekshiradi va tozalaydi (server hisobi): qiymatlar ruxsat etilganlar bilan cheklanadi, ball qayta hisoblanadi, iqtiboslar tekshiriladi.
    Qaytaradi: (transkript matni, tozalangan natija)."""
    if not isinstance(raw, dict):
        raise ValueError("Model javobi obyekt emas")
    text = transcript_text(raw.get("transcript"))
    tnorm = _norm(text)
    purpose = raw.get("purpose") if raw.get("purpose") in PURPOSES else "other"
    is_sales = purpose in SALES
    partial = raw.get("coverage") == "partial" or call.audio_duration + shortfall(call.duration) < call.duration
    stats = {"quotes_total": 0, "quotes_verified": 0}

    def evidence(items):
        out = []
        for e in items if isinstance(items, list) else []:
            if not isinstance(e, dict) or not _text(e.get("quote"), 1):
                continue
            stats["quotes_total"] += 1
            ok = quote_ok(e["quote"], tnorm)
            stats["quotes_verified"] += ok
            if ok:  # dalil to'qib chiqarilmasin: transkriptda yo'q iqtibos tashlanadi
                out.append({"quote": _text(e["quote"], 160), "t": _int(e.get("t"), 0, 86400)})
        return out

    criteria, earned, available = [], 0, 0
    if is_sales:
        by_key = {c.get("key"): c for c in raw.get("criteria") or [] if isinstance(c, dict)}
        for key, (label, top) in CRITERIA.items():
            c = by_key.get(key) or {}
            status = c.get("status") if c.get("status") in STATUSES else "not_assessable"
            score = _int(c.get("score"), 0, top) if status != "not_assessable" else 0
            if status == "missing":
                score = 0
            ev = evidence(c.get("evidence")) if status in ("found", "partial") else []
            criteria.append({"key": key, "label": label, "status": status, "score": score, "max": top, "evidence": ev, "reason": _text(c.get("reason"), 300),
                             "unverified": status in ("found", "partial") and not ev})
            if status != "not_assessable":
                earned += score
                available += top
    normalized = round(earned * 100 / available) if available >= MIN_AVAILABLE and not partial else None
    flags = []
    for f in raw.get("red_flags") or []:
        if isinstance(f, dict) and _text(f.get("label"), 1):
            stats["quotes_total"] += 1
            ok = quote_ok(f.get("quote"), tnorm)
            stats["quotes_verified"] += ok
            flags.append({"label": _text(f["label"], 200), "quote": _text(f.get("quote"), 160) if ok else "", "t": _int(f.get("t"), 0, 86400), "verified": ok})
    fb = raw.get("feedback") if isinstance(raw.get("feedback"), dict) else {}
    nxt = raw.get("next_step") if isinstance(raw.get("next_step"), dict) else {}
    objections = [{"label": _text(o.get("label"), 20), "quote": _text(o.get("quote"), 160), "handled": o.get("handled") if o.get("handled") in STATUSES else "missing"}
                  for o in raw.get("objections") or [] if isinstance(o, dict)][:6]
    return text, {
        "schema_version": "1.0", "purpose": purpose, "purpose_reason": _text(raw.get("purpose_reason"), 300), "is_sales": is_sales,
        "coverage": "partial" if partial else "full", "summary": _text(raw.get("summary"), 600), "agent_heard": _text(raw.get("agent_name_heard"), 60),
        "criteria": criteria, "score": {"earned": earned, "available": available, "normalized": normalized},
        "red_flags": flags[:5], "objections": objections, "next_step": {"agreed": bool(nxt.get("agreed")), "description": _text(nxt.get("description"), 300)},
        "feedback": {"strength": _text(fb.get("strength"), 400), "improvement": _text(fb.get("improvement"), 400), "suggested_phrase": _text(fb.get("suggested_phrase"), 400)},
        "uncertainties": [_text(u, 200) for u in (raw.get("uncertainties") or [])[:5]] if isinstance(raw.get("uncertainties"), list) else [],
        "checks": stats,
    }


def match_staff(heard, branch_id):
    """Suhbatda eshitilgan ismga mos xodim (telefonda gaplasha oladiganlardan): ism bo'laklarini solishtiradi. Topilmasa None."""
    h = _norm(heard)
    if len(h) < 3:
        return None
    best, best_ratio = None, 0.0
    from apps.accounts.models import User

    users = User.objects.filter(role__code__in=operator.ROLES, employment_status=User.Employment.ACTIVE, is_active=True, branches=branch_id)
    for u in users:
        for part in _norm(u.full_name).split():
            ratio = difflib.SequenceMatcher(None, h.replace(" ", ""), part).ratio()
            if ratio > best_ratio:
                best, best_ratio = u, ratio
    return best if best_ratio >= 0.8 else None


def check_agent(call, heard):
    """AI eshitgan ism qo'ng'iroqdagi xodimga mos kelmasa — `agent_heard` yoziladi va Bosh menejerdan tasdiq so'raladi (coach.agent_checks).
    Qaytaradi: mos kelmaydigan xodim yoki None."""
    if not heard:
        return None
    other = match_staff(heard, call.branch_id)
    CallRecord.objects.filter(pk=call.pk).update(agent_heard=heard[:60])
    call.agent_heard = heard[:60]
    if other and other.pk != call.agent_id:
        return other
    return None


def analyze(call, now=None):
    """Bitta qo'ng'iroqni tahlil qiladi va `CallAnalysis` ni saqlaydi. Xatoda yozuv `failed` bo'ladi (qayta urinish `pending` da)."""
    now = now or timezone.now()
    an, _ = CallAnalysis.objects.get_or_create(call=call, rubric_version=RUBRIC_VERSION, defaults={"prompt_version": PROMPT_VERSION})
    attempts = int((an.result or {}).get("attempts", 0)) + 1
    an.status, an.started_at, an.error, an.prompt_version = CallAnalysis.State.PROCESSING, now, "", PROMPT_VERSION
    an.result = {**(an.result or {}), "attempts": attempts}
    an.save(update_fields=["status", "started_at", "error", "prompt_version", "result", "updated_at"])
    try:
        if call.audio_size > MAX_AUDIO_BYTES:
            raise ValueError("Yozuv juda katta")
        with call.audio.open("rb") as f:
            data = f.read()
        from .services import audio_content_type

        user = (f"Qo'ng'iroq: {'kiruvchi' if call.direction == CallRecord.Direction.INCOMING else 'chiquvchi'}, suhbat {call.duration // 60}:{call.duration % 60:02d}. "
                f"Yozuv: {call.audio_duration // 60}:{call.audio_duration % 60:02d}"
                f"{' (suhbatdan qisqa — to`liq emas bo`lishi mumkin)' if call.audio_duration + shortfall(call.duration) < call.duration else ''}.\n"
                f"ERP ko'rsatmasi (taxmin): {erp_hint(call)}.")
        raw = providers.complete_json(SYSTEM.replace("{STAFF}", ", ".join(staff_names(call.branch_id)) or "ma'lum emas"), user,
                                      audio=(data, audio_content_type(call)), timeout=TIMEOUT_S, model=settings.CALL_COACH_MODEL or None)
        text, result = normalize(raw, call)
        result["attempts"] = attempts
        an.transcript, an.result = text, result
        an.purpose, an.is_sales, an.coverage = result["purpose"], result["is_sales"], result["coverage"]
        an.score = result["score"]["normalized"]
        an.status = CallAnalysis.State.DONE if result["is_sales"] else CallAnalysis.State.SKIPPED
        an.provider, an.model, an.error = settings.AI_PROVIDER, providers.used_model(), ""
        result["usage"] = providers.used_usage()  # token sarfi — xarajatni taxmin emas, haqiqiy raqam bo'yicha ko'rish uchun (call_coach --status)
    except Exception as e:  # noqa: BLE001 — bitta qo'ng'iroq xatosi navbatni to'xtatmasin
        log.exception("Qo'ng'iroq tahlili xatosi: %s", call.pk)
        an.status, an.error = CallAnalysis.State.FAILED, str(e)[:300]
        if isinstance(e, providers.QuotaExceeded):  # limit — qo'ng'iroqning aybi emas: urinish sanalmasin, tahlil «tashlab yuborilmasin»
            an.result = {**an.result, "attempts": attempts - 1}
    an.finished_at = timezone.now()
    an.save()
    if an.status in (CallAnalysis.State.DONE, CallAnalysis.State.SKIPPED):
        check_agent(call, an.result.get("agent_heard", ""))
    return an


def degraded(an):
    """Tahlil asosiy (kuchli) model o'rniga zaxira model bilan qilinganmi."""
    return bool(an.model and settings.CALL_COACH_MODEL and an.model != settings.CALL_COACH_MODEL)


def run(limit=5, now=None):
    """Navbatdagi qo'ng'iroqlarni tahlil qiladi. Qaytaradi: [(qo'ng'iroq, tahlil)]."""
    if not settings.CALL_COACH or not providers.configured():
        return []
    return [(call, analyze(call, now)) for call in pending(now, limit)]
