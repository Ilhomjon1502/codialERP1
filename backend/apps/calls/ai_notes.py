"""Suhbatdan keyin AI taklifi (2026-12-18, buyurtmachi so'rovi).

Bu modul Gemini'ni O'ZI chaqirmaydi. Qo'ng'iroq yozuvini `analysis.py` (Gemini: audio → transkript) tahlil qiladi, `claims.py` esa transkriptdan (Gemini: matn) va'dalarni
ajratadi va lidga bog'langan qo'ng'iroqlarda shu chaqiruvning o'zida `note` (izoh, lid holati, qayta bog'lanish vaqti) ham qaytaradi. `tick()` shu `note` dan
`CallSuggestion` yasaydi: hech narsa o'zi yozilmaydi — administrator bosh sahifada («Bugungi ish») maydonlarni tahrirlab «Saqlash»ni bosadi, shunda mavjud
`crm.services.save_call_note` ishlaydi (ruxsat, muddat, audit, bot xabari o'sha qoidalar bilan). Gemini'ga ism va telefon yuborilmaydi (qarang: analysis.py, claims.py).
`run_bot` har daqiqada `tick()` ni chaqiradi (bazadan boshqa narsa qilmaydi). Tahlil `CALL_COACH=1` bo'lganda ishlaydi; taklifni o'chirish — `AI_CALL_NOTES=0`.
"""

import datetime
import logging

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.crm import services as crm

from .claims import wants_note
from .models import CallAnalysis, CallSuggestion

log = logging.getLogger(__name__)
S = CallSuggestion.State
WINDOW = datetime.timedelta(days=3)    # tahlil `analysis.WINDOW` bilan bir xil
EXPIRE = datetime.timedelta(days=3)    # tasdiqlanmagan taklif shuncha vaqtdan keyin ro'yxatdan ketadi
PER_TICK = 20


def enabled():
    return settings.AI_CALL_NOTES


def _when(text, now):
    """«YYYY-MM-DD HH:MM» (mahalliy vaqt) → aware datetime; o'tib ketgan yoki noto'g'ri bo'lsa None."""
    try:
        dt = timezone.make_aware(datetime.datetime.strptime(str(text or "").strip()[:16], "%Y-%m-%d %H:%M"))
    except ValueError:
        return None
    return dt if dt > now else None


def from_note(an, now=None):
    """Tayyor tahlil (`claims.note`) dan taklif yasaydi. Taklif bo'lmasa (suhbat yo'q, yozishga narsa yo'q) — `Kerak emas` holatida saqlanadi (qayta ko'rilmasin)."""
    now = now or timezone.now()
    call = an.call
    note = ((an.result or {}).get("claims") or {}).get("note") or {}
    fields = {"state": S.SKIPPED, "note": "Suhbat bo'lmagan (avtojavob yoki jim yozuv)"}
    if note.get("talked"):
        comment, status = str(note.get("summary") or ""), str(note.get("status") or "")
        callback_at = _when(note.get("callback_at"), now)
        if status == call.lead.status:
            status = ""
        if comment or status or callback_at:
            fields = {"state": S.PENDING, "comment": comment, "status": status, "callback_at": callback_at, "note": str(note.get("why") or "")[:300]}
        else:
            fields = {"state": S.SKIPPED, "note": "Yozishga arziydigan narsa aytilmagan"}
    return CallSuggestion.objects.create(call=call, branch_id=call.branch_id, lead_id=call.lead_id, model=an.model, **fields)


def drop_irrelevant():
    """Kutilayotgan takliflardan o'qiyotgan talaba yoki lid savdosiga aloqasiz suhbatlarni olib tashlaydi (lid keyin o'qishni boshlagan, shartnoma tuzilgan bo'lishi mumkin)."""
    for sug in CallSuggestion.objects.filter(state=S.PENDING).select_related("call", "lead__student"):
        an = CallAnalysis.objects.filter(call=sug.call).order_by("-created_at").first()
        if an is None or not wants_note(an):
            sug.state, sug.error = S.SKIPPED, "O'quvchi o'qiyapti yoki lid savdosi emas"
            sug.save(update_fields=["state", "error", "updated_at"])


def tick(now=None):
    """Tayyor tahlillardan takliflar yasaydi, eskirganlarni ro'yxatdan oladi. Qaytaradi: yaratilgan takliflar soni."""
    if not enabled():
        return 0
    now = now or timezone.now()
    CallSuggestion.objects.filter(state=S.PENDING, created_at__lt=now - EXPIRE).update(state=S.SKIPPED, error="Eskirdi")
    drop_irrelevant()
    qs = (CallAnalysis.objects.filter(status__in=(CallAnalysis.State.DONE, CallAnalysis.State.SKIPPED), call__lead__isnull=False, call__lead__is_deleted=False,
                                      call__started_at__gte=now - WINDOW, call__suggestion__isnull=True, result__claims__done=True)
          .select_related("call__lead").order_by("call__started_at"))
    n = 0
    for an in qs[:PER_TICK]:
        if "note" in ((an.result or {}).get("claims") or {}) and wants_note(an):  # eski tahlil: `claims.pending` «note» ni qo'shib chiqquncha kutiladi
            from_note(an, now)
            n += 1
    return n


@transaction.atomic
def apply(user, sug, comment, status=None, callback_at=None):
    """«Saqlash»: administrator tahrirlagan qiymatlar lidga yoziladi (izoh majburiy; holat va vaqt — save_call_note qoidalari bilan)."""
    sug = CallSuggestion.objects.select_for_update(of=("self",)).select_related("lead").get(pk=sug.pk)  # of=self: lead — NULL bo'lishi mumkin (PostgreSQL tashqi birlashmani qulflay olmaydi)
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
