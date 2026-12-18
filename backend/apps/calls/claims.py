"""Suhbatdagi va'dalar (buyurtmachi so'rovi 2026-12-17): xodim «kiberxavfsizlikka 15:00 ga yozib qo'ydim» desa — tizimda shu haqiqatan bormi?

Bu modul transkriptdan va'dalarni ajratadi (`extract`, Gemini matn rejimida — audio qayta yuborilmaydi, shuning uchun eski tahlillarga ham qo'llanadi).
Tizim bilan solishtirish — `verify.py` (Gemini'siz, faqat ERP bazasi).

Maxfiylik: Gemini'ga transkript, sana va kurs NOMLARI ketadi; talaba ismi, qarz va telefon ERP'dan olinmaydi. Dalilsiz va'da yozilmaydi:
iqtibos transkriptda topilmasa tashlanadi (aybdorlik «Gemini shunday dedi» ga tayanmasin).
"""

import datetime
import logging
import re

from django.conf import settings
from django.utils import timezone

from apps.ai_assistant import providers
from apps.core.models import Status
from apps.references.models import Course

from .analysis import RETRY_AFTER, WINDOW, _int, _norm, _text, quote_ok
from .models import CallAnalysis, CallRecord

log = logging.getLogger(__name__)

VERSION = "1"
MAX_ATTEMPTS = 3
MIN_TRANSCRIPT = 200      # shundan qisqa transkriptda va'da bo'lmaydi
TIMEOUT_S = 90
MAX_ITEMS = 8
WEEKDAYS = ("dushanba", "seshanba", "chorshanba", "payshanba", "juma", "shanba", "yakshanba")

KINDS = {
    "lead_recorded": "Lidga yozib qo'ydi",
    "demo_booked": "Sinov darsiga yozdi",
    "enrolled": "Guruhga yozdi / shartnoma",
    "callback_promised": "Qayta qo'ng'iroq kelishuvi",
    "payment_claimed": "To'lov qilinganini aytdi",
}

SYSTEM = """Sen Codial o'quv markazi qabul bo'limi qo'ng'iroq transkriptidan XODIM QILGAN yoki KELISHILGAN aniq harakatlarni ajratasan.
Keyin ularni ERP bazasi bilan solishtiramiz, shuning uchun faqat tekshirsa bo'ladigan va'dalarni yoz.

Turlar (kind):
- lead_recorded: xodim mijozni ro'yxatga olganini aytdi («yozib qo'ydim», «raqamingizni saqladim», «arizangizni qabul qildim»).
- demo_booked: mijoz sinov (bepul) darsga YOZILGANI aytildi (kurs, kun yoki sana, soat).
- enrolled: mijoz guruhga qo'shilgani, shartnoma tuzilgani yoki o'qishni boshlagani aytildi (kurs, guruh vaqti).
- callback_promised: XODIM aniq vaqtda qayta qo'ng'iroq qilishni kelishdi («ertaga 15:00 da qo'ng'iroq qilaman»). Mijoz o'zi qo'ng'iroq qilishini yozma.
- payment_claimed: mijoz to'lov QILGANINI aytdi yoki xodim to'lov qabul qilinganini tasdiqladi (o'tgan zamon). «To'layman» — yozma.

Qoidalar:
1. Faqat transkriptda aniq aytilgan va BAJARILGAN yoki KELISHILGAN narsani yoz. Taklif («xohlasangiz yozib qo'yaman»), savol, rad etilgan yoki taxminiy narsani yozma.
2. Shubha bo'lsa — yozma. Kam, lekin to'g'ri bo'lsin.
3. course — faqat quyidagi ro'yxatdagi nomlardan AYNAN biri; aniq bo'lmasa bo'sh qator.
4. date — faqat aniq kun aytilsa, YYYY-MM-DD (qo'ng'iroq sanasidan hisobla: «ertaga», «dushanba kuni»); aks holda bo'sh.
   time — soat HH:MM (24 soatlik; «uchda» → 15:00 ekanligi kontekstdan aniq bo'lsa), aniq bo'lmasa bo'sh.
5. quote — transkriptdagi so'zlarning aynan o'zi (≤120 belgi), t — soniya.
6. Bir xil va'dani takrorlama.

Faqat JSON qaytar: {"claims": [{"kind": "...", "course": "", "date": "", "time": "", "quote": "", "t": 0}]}. Va'da bo'lmasa {"claims": []}."""


def course_names():
    return list(Course.objects.filter(status=Status.ACTIVE).values_list("name", flat=True)[:60])


def normalize(raw, call, transcript, names):
    """Model javobini tozalaydi: tur, kurs, sana va soat tekshiriladi; iqtibosi transkriptda yo'q va'da tashlanadi. Qaytaradi: [{kind, course, date, time, quote, t}]."""
    tnorm = _norm(transcript)
    by_name = {n.lower(): n for n in names}
    day = timezone.localtime(call.started_at).date()
    out, seen = [], set()
    for c in (raw.get("claims") if isinstance(raw, dict) else None) or []:
        if not isinstance(c, dict) or c.get("kind") not in KINDS or not quote_ok(c.get("quote"), tnorm):
            continue
        course = by_name.get(str(c.get("course") or "").strip().lower(), "")
        when = ""
        try:
            d = datetime.date.fromisoformat(str(c.get("date") or "")[:10])
            when = d.isoformat() if abs((d - day).days) <= 62 else ""
        except ValueError:
            pass
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(c.get("time") or "").strip())
        at = f"{int(m[1]):02d}:{m[2]}" if m and int(m[1]) < 24 and int(m[2]) < 60 else ""
        key = (c["kind"], course, when, at)
        if key in seen:
            continue
        seen.add(key)
        out.append({"kind": c["kind"], "course": course, "date": when, "time": at, "quote": _text(c.get("quote"), 160), "t": _int(c.get("t"), 0, 86400)})
    return out[:MAX_ITEMS]


def extract(an, now=None):
    """Bitta tahlilning transkriptidan va'dalarni ajratadi va `an.result["claims"]` ga yozadi. Xatoda urinish soni oshadi (qayta urinish `pending` da)."""
    now = now or timezone.now()
    call = an.call
    prev = (an.result or {}).get("claims") or {}
    claims = {"v": VERSION, "at": now.isoformat(), "attempts": int(prev.get("attempts", 0)) + 1, "items": []}
    names = course_names()
    day = timezone.localtime(call.started_at)
    user = (f"Qo'ng'iroq sanasi: {day:%Y-%m-%d} ({WEEKDAYS[day.weekday()]}), soat {day:%H:%M}. "
            f"Yo'nalish: {'kiruvchi' if call.direction == CallRecord.Direction.INCOMING else 'chiquvchi'}.\nKurslar: {', '.join(names) or 'yo`q'}.\n\nTranskript:\n{an.transcript}")
    try:
        raw = providers.complete_json(SYSTEM, user, timeout=TIMEOUT_S)  # oddiy matn vazifasi: tez lite model, kuchli modelning limiti audio tahlilga qolsin
        claims["items"] = normalize(raw, call, an.transcript, names)
        claims["done"] = True
        claims["usage"], claims["model"] = providers.used_usage(), providers.used_model()
    except Exception as e:  # noqa: BLE001 — bitta xato navbatni to'xtatmasin
        log.exception("Va'dalarni ajratish xatosi: %s", an.pk)
        claims["error"] = str(e)[:200]
        if isinstance(e, providers.QuotaExceeded):
            claims["attempts"] -= 1  # limit — bizning xatomiz emas, urinish sanalmaydi
    an.result = {**(an.result or {}), "claims": claims}
    an.save(update_fields=["result", "updated_at"])
    return claims


def pending(now=None, limit=10):
    """Transkripti bor, lekin va'dalari hali ajratilmagan tahlillar (xato bo'lsa — RETRY_AFTER dan keyin, MAX_ATTEMPTS martagacha)."""
    now = now or timezone.now()
    qs = (CallAnalysis.objects.filter(status__in=(CallAnalysis.State.DONE, CallAnalysis.State.SKIPPED), call__started_at__gte=now - WINDOW)
          .exclude(transcript="").select_related("call").order_by("call__started_at"))
    out = []
    for an in qs:
        c = (an.result or {}).get("claims") or {}
        if c.get("done"):
            continue
        if c and (c.get("attempts", 0) >= MAX_ATTEMPTS or (c.get("at") and now - datetime.datetime.fromisoformat(c["at"]) < RETRY_AFTER)):
            continue
        out.append(an)
        if len(out) >= limit:
            break
    return out


def run(limit=10, now=None):
    """Navbatdagi tahlillardan va'dalarni ajratadi. Qaytaradi: tahlillar soni."""
    if not settings.CALL_COACH or not providers.configured():
        return 0
    todo = [an for an in pending(now, limit) if len(an.transcript) >= MIN_TRANSCRIPT or _mark_empty(an)]
    for an in todo:
        extract(an, now)
    return len(todo)


def _mark_empty(an):
    """Juda qisqa transkript: va'da yo'q, Gemini'ga murojaat qilinmaydi."""
    an.result = {**(an.result or {}), "claims": {"v": VERSION, "at": timezone.now().isoformat(), "attempts": 0, "items": [], "done": True}}
    an.save(update_fields=["result", "updated_at"])
    return False
