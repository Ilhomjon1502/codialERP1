"""Suhbatdan keyin AI taklifi (2026-12-18, buyurtmachi so'rovi).

Qabul telefonidagi suhbat yozuvi ERP'ga tushgach (`CallRecord.audio`), lidga bog'langan gaplashilgan qo'ng'iroq uchun Gemini ovozni tinglab
taklif tayyorlaydi: lo'nda izoh, lid holati va qayta bog'lanish sanasi-vaqti (`CallSuggestion`). Hech narsa o'zi yozilmaydi: administrator bosh sahifada
(«Bugungi ish») maydonlarni tahrirlab «Saqlash»ni bosadi — shunda mavjud `crm.services.save_call_note` ishlaydi (ruxsat, muddat, audit, bot xabari o'sha qoidalar bilan).
Gemini'ga faqat ovoz va lid holati/kursi boradi (ism va telefon yuborilmaydi). `run_bot` har daqiqada `tick()` ni chaqiradi; o'chirish — `AI_CALL_NOTES=0`.
"""

import datetime
import logging
import time

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.ai_assistant import providers
from apps.crm import services as crm
from apps.crm.models import Lead

from . import services
from .models import CallRecord, CallSuggestion
from .rec_watch import shortfall

log = logging.getLogger(__name__)
S = CallSuggestion.State
D = CallRecord.Direction
SETTLE = datetime.timedelta(seconds=60)          # yozuv yuklangach biroz kutamiz (uzunroq nusxa kelishi mumkin)
WINDOW = datetime.timedelta(days=2)              # shu muddatdan eski yozuvlar tahlil qilinmaydi
EXPIRE = datetime.timedelta(days=3)              # tasdiqlanmagan taklif shuncha vaqtdan keyin ro'yxatdan ketadi
RETRY_AFTER = datetime.timedelta(minutes=5)      # Gemini xatosidan keyin qayta urinish
MAX_TRIES = 3
INCOMPLETE_WAIT = datetime.timedelta(minutes=30)  # yozuv suhbatdan qisqa: to'liq fayl kelishini kutamiz (ig_audio.py bilan bir xil)
COMPLETE_GAP = 15
MIN_TALK = 15                                    # soniya: bundan qisqa suhbat — javob beruvchi/uzilgan qo'ng'iroq
MIN_BYTES = 1024
MAX_BYTES = 15 * 1024 * 1024                     # Gemini'ga inline yuboriladi
TIMEOUT_S = 45
PER_TICK = 1                                     # bot jarayoni kutib qolmasin


def enabled():
    return settings.AI_CALL_NOTES and providers.configured()


def _system(lead, now):
    weekdays = ["dushanba", "seshanba", "chorshanba", "payshanba", "juma", "shanba", "yakshanba"]
    statuses = "\n".join(f'  "{v}" — {label}' for v, label in Lead.LeadStatus.choices)
    cb = timezone.localtime(lead.callback_at).strftime("%Y-%m-%d %H:%M") if lead.callback_at else "belgilanmagan"
    return (
        "Siz Codial o'quv markazi (Farg'ona, IT kurslari) ERP tizimining yordamchisisiz. Quyida administrator va mijoz (o'quvchi yoki ota-ona) "
        "o'rtasidagi telefon suhbati yozuvi. Uni tinglab, administrator ERP'ga kiritadigan yozuvni tayyorlang. Suhbat o'zbek tilida (ba'zan ruscha so'zlar bilan).\n\n"
        f"Hozir: {now:%Y-%m-%d %H:%M}, {weekdays[now.weekday()]}.\n"
        f"Lid hozirgi holati: {lead.status} — {lead.get_status_display()}. Kurs: {lead.course.name if lead.course_id else 'ko`rsatilmagan'}. "
        f"Hozirgi qayta bog'lanish vaqti: {cb}.\n\n"
        "Faqat JSON qaytaring:\n"
        '{"talked": true|false, "summary": "...", "status": "1".."8"|null, "callback_at": "YYYY-MM-DD HH:MM"|null, "why": "..."}\n\n'
        "Qoidalar:\n"
        "- talked: suhbatda mijoz bilan haqiqiy gaplashildimi (avtojavob, ovozli pochta, jim yozuv, noto'g'ri raqam — false; false bo'lsa qolganlarini bo'sh qoldiring).\n"
        "- summary: ERP izohi uchun 1–3 qisqa jumla o'zbekcha: mijoz nima so'radi/dedi (kurs, narx, vaqt, yosh, noutbuk, qaror, e'tiroz) va nima kelishildi. "
        "Faqat suhbatda aytilganini yozing, o'zingizdan to'qimang. Telefon raqamlarini yozmang.\n"
        f"- status: lid holati faqat suhbatdan aniq kelib chiqsa o'zgartiring, aks holda null (holat o'zgarmaydi):\n{statuses}\n"
        "  «Keyinroq qo'ng'iroq qiling», «o'ylab ko'raman», «dadam bilan maslahatlashaman» → \"1\"; guruh to'lishini kutayotgan → \"2\"; "
        "sinov darsiga kelishga aniq rozi bo'ldi → \"3\"; aniq rad etdi → \"6\"; hozir emas, oylar keyin → \"8\".\n"
        "- callback_at: mijoz yoki administrator aytgan keyingi aloqa vaqti (\"ertaga kechqurun\" → ertaga 18:00, \"ertaga ertalab\" → 10:00, "
        "\"haftadan keyin\" → 7 kun keyin 10:00, soat aytilsa shuni oling). Hozirdan keyingi vaqt bo'lsin. Aytilmagan bo'lsa null.\n"
        "- why: status va callback_at ni nimadan chiqarganingiz: suhbatdan qisqa iqtibos (ko'pi bilan 1 jumla)."
    )


def _mime(call):
    return services.audio_content_type(call) if call.audio else "application/octet-stream"


def analyze(call, now=None):
    """Gemini'ga ovozni yuboradi. Qaytaradi: (dict, model, ms). Xatoda providers.ProviderError."""
    now = timezone.localtime(now or timezone.now())
    with call.audio.open("rb") as f:
        data = f.read()
    t0 = time.monotonic()
    out = providers.complete_json(_system(call.lead, now), "Suhbat yozuvi ilova qilingan.", audio=(data, _mime(call)), timeout=TIMEOUT_S)
    return out, providers.used_model(), int((time.monotonic() - t0) * 1000)


def _when(text, now):
    """«YYYY-MM-DD HH:MM» (mahalliy vaqt) → aware datetime; o'tib ketgan yoki noto'g'ri bo'lsa None."""
    text = str(text or "").strip().replace("T", " ")[:16]
    try:
        dt = timezone.make_aware(datetime.datetime.strptime(text, "%Y-%m-%d %H:%M"))
    except ValueError:
        return None
    return dt if dt > now else None


def clean_result(out, lead, now):
    """Gemini javobini tekshiradi. Qaytaradi: dict(state, comment, status, callback_at, note)."""
    if not out.get("talked"):
        return {"state": S.SKIPPED, "note": "Suhbat bo'lmagan (avtojavob yoki jim yozuv)"}
    comment = " ".join(str(out.get("summary") or "").split())[:1000]
    status = str(out.get("status") or "").strip()
    if status not in Lead.LeadStatus.values or status == lead.status:
        status = ""
    callback_at = _when(out.get("callback_at"), now)
    note = " ".join(str(out.get("why") or "").split())[:300]
    if not (comment or status or callback_at):
        return {"state": S.SKIPPED, "note": "Yozishga arziydigan narsa aytilmagan"}
    return {"state": S.PENDING, "comment": comment, "status": status, "callback_at": callback_at, "note": note}


def process(call, now=None):
    """Bitta qo'ng'iroq uchun taklif tayyorlaydi va saqlaydi."""
    now = now or timezone.now()
    sug, _ = CallSuggestion.objects.get_or_create(call=call, defaults={"branch_id": call.branch_id, "lead_id": call.lead_id})
    sug.tries += 1
    try:
        if call.audio_size > MAX_BYTES:
            res, model, ms = {"state": S.SKIPPED, "note": "Yozuv juda katta"}, "", 0
        else:
            out, model, ms = analyze(call, now)
            res = clean_result(out, call.lead, timezone.localtime(now))
    except Exception as e:  # noqa: BLE001 — Gemini, fayl yoki tarmoq xatosi: keyingi urinishda qayta
        log.warning("Qo'ng'iroq tahlili xato (%s): %s", call.pk, e)
        sug.state, sug.error = S.ERROR, str(e)[:300]
        if sug.tries >= MAX_TRIES:
            sug.state = S.SKIPPED
        sug.save()
        return sug
    sug.state, sug.error, sug.model, sug.ms = res["state"], "", model, ms
    sug.comment, sug.status = res.get("comment", ""), res.get("status", "")
    sug.callback_at, sug.note = res.get("callback_at"), res.get("note", "")
    sug.save()
    return sug


def candidates(now):
    # tahlil qilingan yoki xatosi qayta urinishga hali tayyor bo'lmagan qo'ng'iroqlar chiqariladi
    retry_ready = Q(state=S.ERROR, tries__lt=MAX_TRIES, updated_at__lte=now - RETRY_AFTER)
    blocked = CallSuggestion.objects.exclude(retry_ready).values("call_id")
    qs = (CallRecord.objects.filter(direction__in=[D.OUTGOING, D.INCOMING], duration__gte=MIN_TALK, lead__isnull=False, lead__is_deleted=False,
                                    audio_at__gte=now - WINDOW, audio_at__lte=now - SETTLE, audio_size__gte=MIN_BYTES)
          .exclude(audio="").exclude(pk__in=blocked).select_related("lead__course").order_by("audio_at"))
    for call in qs:
        ended = call.started_at + datetime.timedelta(seconds=call.duration)
        # yozuv suhbatdan qisqa bo'lsa — to'liq fayl kelguncha kutamiz (kelmasa 30 daqiqadan keyin borini tahlil qilamiz)
        if (call.audio_duration or 0) + max(COMPLETE_GAP, shortfall(call.duration)) < call.duration and ended > now - INCOMPLETE_WAIT:
            continue
        yield call


def tick(now=None):
    """Tayyor yozuvlarni tahlil qiladi, eskirgan takliflarni ro'yxatdan oladi. Qaytaradi: tahlil qilinganlar soni."""
    if not enabled():
        return 0
    now = now or timezone.now()
    CallSuggestion.objects.filter(state=S.PENDING, created_at__lt=now - EXPIRE).update(state=S.SKIPPED, error="Eskirdi")
    n = 0
    for call in candidates(now):
        process(call, now)
        n += 1
        if n >= PER_TICK:
            break
    return n


@transaction.atomic
def apply(user, sug, comment, status=None, callback_at=None):
    """«Saqlash»: administrator tahrirlagan qiymatlar lidga yoziladi (izoh majburiy; holat va vaqt — save_call_note qoidalari bilan)."""
    sug = CallSuggestion.objects.select_for_update().select_related("lead").get(pk=sug.pk)
    if sug.state != S.PENDING:
        raise ValidationError({"detail": f"Bu taklif allaqachon hal qilingan ({sug.state})"})
    lead = sug.lead
    if lead is None or lead.is_deleted:
        raise ValidationError({"detail": "Lid topilmadi yoki o'chirilgan"})
    crm.save_call_note(user, lead, comment, status or None, callback_at)
    sug.state, sug.decided_by, sug.decided_at = S.APPLIED, user, timezone.now()
    sug.applied_comment, sug.applied_status, sug.applied_callback_at = str(comment).strip(), status or "", callback_at
    sug.updated_by = user
    sug.save()
    return sug


@transaction.atomic
def dismiss(user, sug):
    sug = CallSuggestion.objects.select_for_update().get(pk=sug.pk)
    if sug.state != S.PENDING:
        raise ValidationError({"detail": f"Bu taklif allaqachon hal qilingan ({sug.state})"})
    sug.state, sug.decided_by, sug.decided_at, sug.updated_by = S.DISMISSED, user, timezone.now(), user
    sug.save()
    return sug


def stats(qs):
    """Taklif sifati: nechta tasdiqlandi, shundan nechtasi tahrirsiz (izoh, holat va vaqt taklifdagidek)."""
    by = {}
    for s in qs.values_list("state", flat=True):
        by[s] = by.get(s, 0) + 1
    applied = list(qs.filter(state=S.APPLIED))
    same = sum(1 for s in applied if s.applied_comment == s.comment and (s.applied_status or "") == (s.status or "")
               and s.applied_callback_at == s.callback_at)
    return {"states": by, "applied": len(applied), "applied_unchanged": same}
