"""Kiruvchi lidlar navbati (2026-11-10): Instagram/Facebook target va saytdan kelgan lidlar.

Bular haqiqiy `Lead` emas — oylik statistika, voronka va marketolog KPI'siga kirmaydi. Administrator+Hisobchi (va Bosh menejer) ular bilan
gaplashadi: haqiqiy lidga qo'shadi (`link`), izoh yozib qayta aloqa vaqtini belgilaydi (`talk`, vaqti kelganda yana bosh sahifada chiqadi
va botdan eslatma boradi) yoki yopadi.
"""

import datetime

from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.core import audit
from apps.core.permissions import NO_PERMISSION, role_code
from apps.core.roles import RoleCode
from apps.references.models import Branch

from . import outcomes, site_sync
from .models import InboxEvent, InboxLead, InboxNote, Lead, Student

ROLES = (RoleCode.ADMIN, RoleCode.BOSH_MENEJER, RoleCode.ADMINISTRATOR_HISOBCHI, RoleCode.MARKETOLOG)  # marketolog: 2026-12-14 (Instagram lidlari — uning ishi)
LEEWAY_MIN = 10
SITE_DEDUP = datetime.timedelta(hours=6)


def allowed(user):
    return bool(user and user.is_authenticated and role_code(user) in ROLES)


def require(user):
    if not allowed(user):
        raise PermissionDenied(NO_PERMISSION)


def _branch():
    return Branch.objects.filter(status="Faol").order_by("created_at").first()


def add(kind, *, phone, name="", course_name="", info="", received_at=None, external_id=None):
    """Navbatga lid qo'shadi (idempotent: tashqi ID bo'yicha; ID yo'q bo'lsa shu raqam va manba, so'nggi 6 soatda — takror emas).
    Qaytaradi: (yozuv, yangi_mi). Filial yo'q yoki telefon bo'sh bo'lsa — (None, False)."""
    branch = _branch()
    if not branch or not phone:
        return None, False
    if external_id:
        found = InboxLead.all_objects.filter(external_id=external_id).first()
        if found:
            return found, False
    now = received_at or timezone.now()
    if not external_id and InboxLead.objects.filter(kind=kind, phone=phone, received_at__gte=now - SITE_DEDUP).exists():
        return None, False
    item = InboxLead.objects.create(branch=branch, kind=kind, external_id=external_id or None, name=(name or "")[:100], phone=phone,
                                    course_name=(course_name or "")[:60], info=(info or "")[:300], received_at=now)
    event(item, "new", now)
    return item, True


def event(item, code, at=None):
    """Lid holati tarixiga qator (kunlik hisobot shundan sanaydi)."""
    return InboxEvent.objects.create(inbox=item, outcome=code, at=at or timezone.now())


def _note(user, item, text):
    n = InboxNote.objects.create(inbox=item, comment=text, created_by=user, updated_by=user)
    audit.log_create(user, n)
    return n


@transaction.atomic
def talk(user, item, comment, *, callback_at=None, close=False, outcome=""):
    """Gaplashildi: izoh majburiy. Yoki qayta aloqa vaqti (kelajakda), yoki «yopish» (qiziqmadi / noto'g'ri raqam) — biri majburiy.
    `outcome` — kunlik hisobot holati (crm/outcomes.py): qayta aloqada `CALLBACK_OUTCOMES`, yopishda `CLOSE_OUTCOMES` dan biri majburiy."""
    require(user)
    if item.status in (InboxLead.Status.LINKED, InboxLead.Status.REJECTED):
        raise ValidationError({"detail": "Bu lid allaqachon yopilgan"})
    text = str(comment or "").strip()
    if not text:
        raise ValidationError({"comment": "Izoh majburiy"})
    if outcome not in (outcomes.CLOSE_OUTCOMES if close else outcomes.CALLBACK_OUTCOMES):
        raise ValidationError({"outcome": "Lid holatini tanlang" if not outcome else "Bu holat tanlangan amalga mos emas"})
    before = audit.snapshot(item)
    if close:
        item.status, item.callback_at = InboxLead.Status.REJECTED, None
    else:
        if not callback_at:
            raise ValidationError({"callback_at": "Qayta aloqa sanasi va vaqtini kiriting (yoki lidni yoping)"})
        if callback_at < timezone.now() - datetime.timedelta(minutes=LEEWAY_MIN):
            raise ValidationError({"callback_at": "Bu vaqt o'tib ketgan — kelajakdagi sana va vaqtni kiriting"})
        item.status, item.callback_at = InboxLead.Status.CALLBACK, callback_at
    item.outcome = outcome
    item.callback_reminded_at = None
    item.updated_by = user
    item.save()
    event(item, outcome)
    _note(user, item, text)
    audit.log_update(user, item, before)
    site_sync.notify(item, text)  # sayt admin paneli «Arizalar» da ham «Bog'lanildi» + izoh
    return item


@transaction.atomic
def link(user, item, lead):
    """Haqiqiy lidga bog'lash (lid saytdagi lid formasi orqali yaratilgan yoki bazada bor edi)."""
    require(user)
    if item.status == InboxLead.Status.LINKED:
        raise ValidationError({"detail": "Bu lid allaqachon lidga qo'shilgan"})
    if lead.branch_id != item.branch_id:
        raise ValidationError({"lead": "Lid boshqa filialdan"})
    before = audit.snapshot(item)
    item.status, item.lead, item.callback_at, item.updated_by = InboxLead.Status.LINKED, lead, None, user
    item.save()
    event(item, "quality")
    _note(user, item, f"✅ Haqiqiy lidga qo'shildi: {lead.student.full_name}")
    audit.log_update(user, item, before)
    site_sync.notify(item, "Kursga yozilish uchun lidga qo'shildi")
    return item


@transaction.atomic
def reopen(user, item):
    require(user)
    if item.status != InboxLead.Status.REJECTED:
        raise ValidationError({"detail": "Faqat yopilgan lidni qayta ochish mumkin"})
    before = audit.snapshot(item)
    item.status, item.updated_by, item.callback_at, item.outcome = InboxLead.Status.NEW, user, None, ""
    item.save()
    event(item, "new")
    _note(user, item, "↩️ Qayta ochildi")
    audit.log_update(user, item, before)
    site_sync.notify(item)
    return item


def known_map(phones):
    """{telefon: {name, lead}} — shu raqam bazadagi talabada bormi (lid bo'lsa uning ID si ham)."""
    phones = {p for p in phones if p}
    if not phones:
        return {}
    out = {}
    for st in Student.objects.filter(Q(phone1__in=phones) | Q(phone2__in=phones)).order_by("created_at"):
        lead = Lead.objects.filter(student=st).order_by("-created_at").first()
        for p in (st.phone1, st.phone2):
            if p in phones:
                out[p] = {"name": st.full_name, "lead": str(lead.pk) if lead else None}
    return out


NO_REASON = "none"  # sababi tanlanmagan eski yopilgan lidlar (filtrda alohida kategoriya)
CALLBACK_ORDER = ["consult", "unreachable", "hesitate"]  # «Qayta aloqa» ichidagi alohida ro'yxatlar tartibi


def filter_outcomes(qs, status, codes):
    """Kategoriya bo'yicha filtr («Qayta aloqa» va «Yopilgan» tablari). Holati tanlanmagan eski yozuvlar: qayta aloqada — Ajidaniya
    (hisobotdagidek), yopilganda — `NO_REASON`."""
    q = Q(outcome__in=[c for c in codes if c != NO_REASON])
    if (status == InboxLead.Status.CALLBACK and "hesitate" in codes) or (status == InboxLead.Status.REJECTED and NO_REASON in codes):
        q |= Q(outcome="")
    return qs.filter(q)


# «Lidga qo'shilgan» tabidagi filtrlar (shartnoma va to'lov)
DEALS = [("contract", "Shartnoma tuzilgan", Q(has_contract=True)), ("paid", "To'lov qilgan", Q(has_payment=True)),
         ("no_contract", "Shartnoma tuzilmagan", Q(has_contract=False))]


def with_deal(qs):
    """`has_contract` / `has_payment`: bog'langan lid talabasiga lid TUSHGANDAN KEYIN shartnoma tuzilganmi va pul to'laganmi.
    Eski o'quvchining avvalgi shartnomasi reklama natijasi deb sanalmaydi; faqat chegirma yozuvi (summa 0) to'lov emas."""
    from apps.education.models import Contract
    from apps.finance.models import Payment

    student = OuterRef("lead__student_id")
    return qs.annotate(
        has_contract=Exists(Contract.objects.filter(student_id=student, created_at__gte=OuterRef("received_at"))),
        has_payment=Exists(Payment.objects.filter(contract__student_id=student, amount__gt=0, created_at__gte=OuterRef("received_at"))))


def filter_deal(qs, codes):
    """`qs` — `with_deal` qo'llangan. Bir nechta kod berilsa — hammasiga mos kelganlar."""
    for code, _label, cond in DEALS:
        if code in codes:
            qs = qs.filter(cond)
    return qs


def categories(qs):
    """Kategoriyalar soni: {callback: [{code, label, count}], rejected: [{code, label, group, count}], linked: [{code, label, count}], linked_total}.
    `qs` — manba va qidiruv filtrlari qo'llangan."""
    callback, rejected = InboxLead.Status.CALLBACK, InboxLead.Status.REJECTED
    rows = qs.filter(status__in=[callback, rejected]).order_by().values_list("status", "outcome").annotate(n=Count("id"))
    n = {(st, code): count for st, code, count in rows}
    cb = [{"code": c, "label": outcomes.LABEL[c], "count": n.get((callback, c), 0) + (n.get((callback, ""), 0) if c == "hesitate" else 0)}
          for c in CALLBACK_ORDER]
    closed = [{"code": c, "label": outcomes.LABEL[c], "group": outcomes.GROUP[c], "count": n.get((rejected, c), 0)} for c in outcomes.CLOSE_OUTCOMES]
    closed.append({"code": NO_REASON, "label": "Sababi belgilanmagan", "group": outcomes.BAD, "count": n.get((rejected, ""), 0)})
    linked = with_deal(qs.filter(status=InboxLead.Status.LINKED)).order_by()
    deals = linked.aggregate(total=Count("pk"), **{code: Count("pk", filter=cond) for code, _label, cond in DEALS})
    return {"callback": cb, "rejected": closed, "linked_total": deals["total"],
            "linked": [{"code": code, "label": label, "count": deals[code]} for code, label, _cond in DEALS]}


def summary(now=None):
    """Bosh sahifa uchun: yangi, qayta aloqa vaqti kelgan, kutayotgan qayta aloqalar."""
    now = now or timezone.now()
    live = InboxLead.objects
    cb = live.filter(status=InboxLead.Status.CALLBACK)
    return {"new": live.filter(status=InboxLead.Status.NEW).count(), "due": cb.filter(callback_at__lte=now).count(),
            "callback": cb.count(), "linked": live.filter(status=InboxLead.Status.LINKED).count(),
            "rejected": live.filter(status=InboxLead.Status.REJECTED).count()}


# ---------- Qo'ng'iroqlar bilan bog'lash (2026-11-10) ----------

def calls_map(items):
    """{inbox_id: {count, last_at, last_direction, last_duration, talked_at, note_due}} — lid tushgandan keyin shu raqam bilan bo'lgan qo'ng'iroqlar
    (telefondan kelgan `calls.CallRecord`). `note_due` — gaplashilgan qo'ng'iroq bor, lekin undan keyin izoh yozilmagan."""
    from apps.calls.models import CallRecord

    items = list(items)
    if not items:
        return {}
    recs = list(CallRecord.objects.filter(phone__in={i.phone for i in items}, started_at__gte=min(i.received_at for i in items)).order_by("started_at"))
    out = {}
    for it in items:
        mine = [r for r in recs if r.phone == it.phone and r.started_at >= it.received_at]
        if not mine:
            continue
        talked = [r for r in mine if r.duration > 0 and r.direction in ("Kiruvchi", "Chiquvchi")]
        last_note = max((n.created_at for n in it.notes.all()), default=None)
        talked_at = talked[-1].started_at if talked else None
        out[it.pk] = {"count": len(mine), "last_at": mine[-1].started_at, "last_direction": mine[-1].direction, "last_duration": mine[-1].duration,
                      "talked_at": talked_at,
                      "note_due": bool(talked_at and it.status in (InboxLead.Status.NEW, InboxLead.Status.CALLBACK) and (not last_note or talked_at > last_note))}
    return out


def open_by_phone(phones):
    """{telefon: {id, kind, name, course, status}} — shu raqamli ochiq (Yangi/Qayta aloqa) kiruvchi lid; qo'ng'iroqlar jurnalida ko'rsatish uchun."""
    phones = {p for p in phones if p}
    if not phones:
        return {}
    out = {}
    for it in InboxLead.objects.filter(phone__in=phones, status__in=[InboxLead.Status.NEW, InboxLead.Status.CALLBACK]).order_by("received_at"):
        out[it.phone] = {"id": str(it.pk), "kind": it.kind, "name": it.name, "course": it.course_name, "status": it.status}
    return out
