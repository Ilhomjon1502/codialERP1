"""Suhbatdagi va'dalar (buyurtmachi so'rovi 2026-12-17): xodim «kiberxavfsizlikka 15:00 ga yozib qo'ydim» desa — tizimda shu haqiqatan bormi?

Bu modul transkriptdan va'dalarni ajratadi (`extract`, Gemini matn rejimida — audio qayta yuborilmaydi, shuning uchun eski tahlillarga ham qo'llanadi).
Tizim bilan solishtirish — `verify.py` (Gemini'siz, faqat ERP bazasi).

2026-12-18: savdo lidi bilan (`wants_note`) qo'ng'iroqlarda shu chaqiruvning o'ziga «suhbatdan keyin izoh» ham qo'shildi (`note`: izoh, lid holati, qayta bog'lanish vaqti) —
alohida Gemini chaqiruvi yo'q; `ai_notes.tick()` uni `CallSuggestion` ga aylantiradi (bosh sahifada administrator tasdiqlaydi).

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


NOTE_ADDON = """

Qo'shimcha (bu qo'ng'iroq LIDga bog'langan): administrator ERP'ga kiritadigan izohni ham tayyorla. JSON'ga "note" kalitini qo'sh:
"note": {"talked": true, "summary": "", "status": null, "callback_at": null, "quote": "", "t": 0}
- talked: mijoz bilan haqiqiy gaplashildimi (avtojavob, jim yozuv, noto'g'ri raqam — false; false bo'lsa qolganlari bo'sh).
- summary: ERP izohi uchun 1–3 qisqa jumla o'zbekcha: mijoz nima so'radi/dedi (kurs, narx, vaqt, yosh, noutbuk, qaror, e'tiroz)
  va nima kelishildi. Faqat aytilganini yoz, telefon raqamini yozma.
- status: lid holatini faqat suhbatdan aniq kelib chiqsa o'zgartir, aks holda null: "1" qayta bog'lanishga («keyinroq qo'ng'iroq qiling»,
  «o'ylab ko'raman», «maslahatlashaman»), "2" yangi guruhga kutyapti, "3" sinov darsiga kelishga aniq rozi, "6" aniq rad etdi,
  "8" keyinroq o'qiydi (oylar keyin). Hozirgi holat bilan bir xil bo'lsa null.
- callback_at: mijoz yoki xodim aytgan KEYINGI aloqa vaqti "YYYY-MM-DD HH:MM" («ertaga kechqurun» → 18:00, «ertaga ertalab» → 10:00,
  «haftadan keyin» → 7 kun keyin 10:00), aytilmagan bo'lsa null.
- quote, t: status yoki callback_at ni asoslagan iqtibos (transkriptdagi aynan so'zlar, ≤120 belgi). Iqtibos bo'lmasa status va callback_at ni null qoldir."""

NOT_LEAD_PURPOSES = ("existing_student", "parent_progress")  # analysis.PURPOSES: mavjud o'quvchi / ota-ona bilan o'zlashtirish — lid savdosi emas


def wants_note(an):
    """Lid izohi (`note`) faqat haqiqiy lid bilan savdo suhbatida so'raladi. O'qiyotgan talaba (lidi 5-holatda yoki shartnomasi bor) yoki mavjud o'quvchi/ota-ona
    bilan suhbat (dars, to'lov, kelmagani) lidga aloqasi yo'q — unga «Keyinroq o'qiydi» kabi taklif chiqmasligi kerak."""
    from apps.crm.services import has_contract

    call = an.call
    if not call.lead_id or an.purpose in NOT_LEAD_PURPOSES:
        return False
    return call.lead.status != "5" and not has_contract(call.lead.student)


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


def normalize_note(raw, call, transcript):
    """`note` ni tozalaydi. Holat va vaqt faqat iqtibosi transkriptda topilsa qoladi (uydirma bo'lmasin); izoh esa har holda. Qaytaradi: dict yoki {talked: False}."""
    raw = raw.get("note") if isinstance(raw, dict) else None
    if not isinstance(raw, dict) or not raw.get("talked"):
        return {"talked": False}
    verified = quote_ok(raw.get("quote"), _norm(transcript))
    status = str(raw.get("status") or "").strip()
    if status not in ("1", "2", "3", "6", "8") or status == call.lead.status or not verified:
        status = ""
    at = ""
    if verified:
        m = re.fullmatch(r"(\d{4}-\d{2}-\d{2}) (\d{1,2}):(\d{2})", str(raw.get("callback_at") or "").strip())
        at = f"{m[1]} {int(m[2]):02d}:{m[3]}" if m and int(m[2]) < 24 and int(m[3]) < 60 else ""
    return {"talked": True, "summary": " ".join(str(raw.get("summary") or "").split())[:1000], "status": status, "callback_at": at,
            "why": _text(raw.get("quote"), 160) if verified else ""}


def extract(an, now=None):
    """Bitta tahlilning transkriptidan va'dalarni ajratadi va `an.result["claims"]` ga yozadi. Xatoda urinish soni oshadi (qayta urinish `pending` da)."""
    now = now or timezone.now()
    call = an.call
    prev = (an.result or {}).get("claims") or {}
    claims = {"v": VERSION, "at": now.isoformat(), "attempts": int(prev.get("attempts", 0)) + 1, "items": []}
    names = course_names()
    day = timezone.localtime(call.started_at)
    lead = call.lead if wants_note(an) else None
    hint = f"Lid hozirgi holati: {lead.status} — {lead.get_status_display()}; kurs: {lead.course.name if lead.course_id else 'ko`rsatilmagan'}.\n" if lead else ""
    user = (f"Qo'ng'iroq sanasi: {day:%Y-%m-%d} ({WEEKDAYS[day.weekday()]}), soat {day:%H:%M}. "
            f"Yo'nalish: {'kiruvchi' if call.direction == CallRecord.Direction.INCOMING else 'chiquvchi'}.\n{hint}"
            f"Kurslar: {', '.join(names) or 'yo`q'}.\n\nTranskript:\n{an.transcript}")
    try:
        raw = providers.complete_json(SYSTEM + (NOTE_ADDON if lead else ""), user, timeout=TIMEOUT_S)  # oddiy matn vazifasi: tez lite model, kuchli modelning limiti audio tahlilga qolsin
        claims["items"] = normalize(raw, call, an.transcript, names)
        if lead:
            claims["note"] = normalize_note(raw, call, an.transcript)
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
          .exclude(transcript="").select_related("call__lead__course").order_by("call__started_at"))
    out = []
    for an in qs:
        c = (an.result or {}).get("claims") or {}
        if c.get("done") and ("note" in c or not wants_note(an)):  # savdo lidi qo'ng'irog'ida «note» bo'lmasa (eski tahlil) — bir marta qayta ajratiladi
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
    claims = {"v": VERSION, "at": timezone.now().isoformat(), "attempts": 0, "items": [], "done": True}
    if wants_note(an):
        claims["note"] = {"talked": False}
    an.result = {**(an.result or {}), "claims": claims}
    an.save(update_fields=["result", "updated_at"])
    return False
