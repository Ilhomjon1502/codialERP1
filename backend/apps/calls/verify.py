"""Suhbatdagi va'dalarni ERP bazasi bilan solishtirish (2026-12-17). Gemini ishlatilmaydi: faqat qo'ng'iroq raqami bo'yicha lid, shartnoma, to'lov va qayta aloqa vaqti.

Har va'da uchun hukm (`verdict`): ok — tizimda bor va mos; warn — bor, lekin farq qiladi (kurs, soat, kun, holat); missing — tizimda yo'q;
unknown — tekshirib bo'lmaydi (raqam yashirin, bazada shaxs yo'q va h.k.). Izoh (`note`) o'zbekcha, Bosh menejer o'qiydi.
Tekshiruv 19:00 xulosadan oldin qayta o'tkaziladi — xodimlarga kun davomida yozib olishga vaqt beriladi.
"""

import datetime

from django.db.models import Q
from django.utils import timezone

from apps.crm.models import InboxLead, Lead, Parent, Student
from apps.education.models import Contract
from apps.finance.models import Payment

from .models import CallRecord

OK, WARN, MISSING, UNKNOWN = "ok", "warn", "missing", "unknown"
ICONS = {OK: "✅", WARN: "🟡", MISSING: "❌", UNKNOWN: "▫️"}
SLACK = datetime.timedelta(hours=2)      # kelishilgan qayta qo'ng'iroq vaqti va tizimdagi farqi shundan oshmasa — mos
FRESH = datetime.timedelta(minutes=10)   # lid suhbatdan shuncha oldin ham yaratilgan bo'lsa — «yangi»
STARTED = ("3", "4", "5")                # lid holatlari: sinov darsga yozildi / qatnashdi / o'qishni boshladi


def _t(value):
    return value.strftime("%H:%M") if value else ""


def people(call):
    """Qo'ng'iroq raqamiga tegishli talabalar: raqam talabaning 1/2-telefoni yoki vasiyniki (vasiyning barcha farzandlari), jurnalda bog'langan talaba ham."""
    q = Q()
    if call.phone:
        parents = Parent.objects.filter(branch_id=call.branch_id, phone=call.phone)
        q |= Q(phone1=call.phone) | Q(phone2=call.phone) | Q(parent__in=parents)
    if call.student_id:
        q |= Q(pk=call.student_id)
    return list(Student.objects.filter(q, branch_id=call.branch_id)) if q else []


def _pick(items, course):
    """Kurs bo'yicha mosini (yoki oxirgisini) tanlaydi."""
    if course:
        same = [x for x in items if x.course.name.lower() == course.lower()]
        if same:
            return same[-1], True
        return items[-1], False
    return items[-1], True


def _item(verdict, note):
    return {"verdict": verdict, "note": note}


def _lead_state(lead):
    parts = [f"«{lead.course.name}»", lead.get_status_display()]
    if lead.group_id:
        parts.append(f"guruh {_t(lead.group.time.start_time)}")
    elif lead.preferred_times.all():
        parts.append("vaqt " + ", ".join(sorted(_t(t.start_time) for t in lead.preferred_times.all())))
    if lead.demo_date:
        parts.append(f"sinov {lead.demo_date:%d.%m}")
    return ", ".join(parts)


def _time_problem(claim, lead):
    """Suhbatdagi soat lidning guruhi yoki ma'qul vaqtlariga mosmi. Qaytaradi: muammo matni yoki ''."""
    if not claim["time"]:
        return ""
    if lead.group_id:
        have = _t(lead.group.time.start_time)
        return "" if have == claim["time"] else f"guruh soati {have}, suhbatda {claim['time']}"
    times = sorted(_t(t.start_time) for t in lead.preferred_times.all())
    if times:
        return "" if claim["time"] in times else f"ma'qul vaqt {', '.join(times)}, suhbatda {claim['time']}"
    return f"tizimda dars vaqti yozilmagan (suhbatda {claim['time']})"


def _inbox(call):
    """Raqam hali ishlanmagan Instagram/sayt navbatida (haqiqiy lidga aylanmagan) bo'lsa — shu yozuv."""
    if not call.phone:
        return None
    return InboxLead.objects.filter(branch_id=call.branch_id, phone=call.phone, status__in=(InboxLead.Status.NEW, InboxLead.Status.CALLBACK)).first()


def _lead_missing(call, claim):
    if _inbox(call) and claim["kind"] in ("lead_recorded", "demo_booked"):
        return _item(MISSING, "Lid yaratilmagan: raqam faqat Instagram/sayt navbatida (haqiqiy lid emas)")
    return _item(MISSING, "Bazada bu raqamga lid yo'q")


def _lead(call, claim, students):
    leads = list(Lead.objects.filter(branch_id=call.branch_id, student__in=students).select_related("course", "group__time").prefetch_related("preferred_times").order_by("created_at"))
    if not leads:
        return _lead_missing(call, claim)
    lead, course_ok = _pick(leads, claim["course"])
    age = "yangi lid" if lead.created_at >= call.started_at - FRESH else f"lid avvaldan bor ({timezone.localtime(lead.created_at):%d.%m})"
    problems = []
    if not course_ok:
        problems.append(f"lidda kurs «{lead.course.name}», suhbatda «{claim['course']}»")
    if claim["kind"] == "demo_booked":
        if lead.status not in STARTED and not lead.demo_date:
            problems.append(f"lid holati «{lead.get_status_display()}» — «Sinov darsga yozildi» emas")
        if claim["date"] and lead.demo_date and lead.demo_date.isoformat() != claim["date"]:
            problems.append(f"sinov kuni {lead.demo_date:%d.%m}, suhbatda {datetime.date.fromisoformat(claim['date']):%d.%m}")
        elif claim["date"] and not lead.demo_date:
            problems.append("sinov kuni kiritilmagan")
        problem = _time_problem(claim, lead)
        if problem:
            problems.append(problem)
    elif claim["time"]:
        problem = _time_problem(claim, lead)
        if problem:
            problems.append(problem)
    state = f"{age}: {_lead_state(lead)}"
    return _item(WARN, "; ".join(problems) + f" [{state}]") if problems else _item(OK, state)


def _enrolled(call, claim, students):
    contracts = list(Contract.objects.filter(branch_id=call.branch_id, student__in=students).select_related("course", "group__time").order_by("start_date"))
    if not contracts:
        lead = Lead.objects.filter(branch_id=call.branch_id, student__in=students).select_related("course", "group__time").first()
        return _item(MISSING, "Shartnoma yo'q" + (f" (lid: {lead.get_status_display()}, «{lead.course.name}»)" if lead else ", lid ham yo'q"))
    ct, course_ok = _pick(contracts, claim["course"])
    problems = []
    if not course_ok:
        problems.append(f"shartnoma kursi «{ct.course.name}», suhbatda «{claim['course']}»")
    if claim["time"] and _t(ct.group.time.start_time) != claim["time"]:
        problems.append(f"guruh soati {_t(ct.group.time.start_time)}, suhbatda {claim['time']}")
    state = f"shartnoma №{ct.number}, «{ct.course.name}», guruh {_t(ct.group.time.start_time)}, {ct.start_date:%d.%m}dan"
    return _item(WARN, "; ".join(problems) + f" [{state}]") if problems else _item(OK, state)


def _callback(call, claim, students, now):
    when = None
    if claim["date"]:
        h, m = (int(x) for x in (claim["time"] or "00:00").split(":"))
        when = timezone.make_aware(datetime.datetime.combine(datetime.date.fromisoformat(claim["date"]), datetime.time(h, m)))
    leads = Lead.objects.filter(branch_id=call.branch_id, student__in=students, callback_at__isnull=False).order_by("-callback_at")
    lead = leads.first()
    inbox = InboxLead.objects.filter(branch_id=call.branch_id, phone=call.phone, callback_at__isnull=False).order_by("-callback_at").first() if call.phone else None
    planned = lead.callback_at if lead else (inbox.callback_at if inbox else None)
    if when and claim["time"] and when < now:  # vaqti o'tgan (soat aytilmagan bo'lsa kun oxirigacha kutamiz): qayta qo'ng'iroq haqiqatan bo'ldimi
        done = call.phone and CallRecord.objects.filter(branch_id=call.branch_id, phone=call.phone, direction=CallRecord.Direction.OUTGOING, started_at__gte=when - SLACK).exists()
        if done:
            return _item(OK, f"Qayta qo'ng'iroq qilingan ({timezone.localtime(when):%d.%m %H:%M} atrofida)")
        return _item(MISSING if not planned else WARN, f"Kelishilgan vaqt ({timezone.localtime(when):%d.%m %H:%M}) o'tdi, qayta qo'ng'iroq yo'q"
                     + (f"; tizimda eslatma {timezone.localtime(planned):%d.%m %H:%M}" if planned else ""))
    if not planned:
        return _item(MISSING, "Qayta bog'lanish vaqti tizimga kiritilmagan" if students else "Bazada bu raqam yo'q — qayta bog'lanish belgilanmagan")
    local = timezone.localtime(planned)
    if when and claim["time"] and abs(planned - when) > SLACK:
        return _item(WARN, f"Tizimda qayta aloqa {local:%d.%m %H:%M}, suhbatda {timezone.localtime(when):%d.%m %H:%M}")
    if when and not claim["time"] and local.date() != timezone.localtime(when).date():
        return _item(WARN, f"Tizimda qayta aloqa {local:%d.%m %H:%M}, suhbatda {timezone.localtime(when):%d.%m}")
    return _item(OK, f"Qayta aloqa belgilangan: {local:%d.%m %H:%M}")


def _payment(call, claim, students):
    contracts = list(Contract.objects.filter(branch_id=call.branch_id, student__in=students).values_list("pk", flat=True))
    if not contracts:
        return _item(UNKNOWN, "Bu raqam bo'yicha shartnoma topilmadi")
    since = timezone.localtime(call.started_at).date() - datetime.timedelta(days=1)
    pay = Payment.objects.filter(contract_id__in=contracts, date__gte=since).order_by("-date").first()
    if pay:
        return _item(OK, f"To'lov bor: {pay.date:%d.%m}, {int(pay.amount):,} so'm".replace(",", " "))
    return _item(MISSING, f"{since:%d.%m} dan beri to'lov yozilmagan")


def check(call, items, now=None):
    """Har va'daga hukm qo'shadi. Qaytaradi: [{...va'da, verdict, note}] (yangi ro'yxat)."""
    now = now or timezone.now()
    students = people(call)
    out = []
    for claim in items:
        if not call.phone and not call.student_id:
            res = _item(UNKNOWN, "Raqam yashirin — tekshirib bo'lmaydi")
        elif claim["kind"] == "callback_promised":
            res = _callback(call, claim, students, now)
        elif not students and claim["kind"] != "payment_claimed" and not _inbox(call):
            res = _item(MISSING, "Bazada bu raqamga talaba ham, lid ham yo'q")
        elif claim["kind"] in ("lead_recorded", "demo_booked"):
            res = _lead(call, claim, students) if students else _lead_missing(call, claim)
        elif claim["kind"] == "enrolled":
            res = _enrolled(call, claim, students)
        elif claim["kind"] == "payment_claimed":
            res = _payment(call, claim, students)
        else:
            res = _item(UNKNOWN, "Bu turdagi va'dani tekshirib bo'lmaydi")
        out.append({**claim, **res})
    return out


def refresh(an, now=None, save=True):
    """Tahlildagi va'dalarni hozirgi ERP holatiga qarab qayta tekshiradi. Qaytaradi: hukmli ro'yxat."""
    now = now or timezone.now()
    claims = (an.result or {}).get("claims") or {}
    items = [{k: c[k] for k in ("kind", "course", "date", "time", "quote", "t")} for c in claims.get("items", [])]
    checked = check(an.call, items, now)
    if checked:
        an.result = {**an.result, "claims": {**claims, "items": checked, "verified_at": now.isoformat()}}  # xotirada doim; bazaga faqat `save`
        if save:
            an.save(update_fields=["result", "updated_at"])
    return checked


def counts(items):
    out = {OK: 0, WARN: 0, MISSING: 0, UNKNOWN: 0}
    for c in items:
        out[c.get("verdict", UNKNOWN)] = out.get(c.get("verdict", UNKNOWN), 0) + 1
    return out
