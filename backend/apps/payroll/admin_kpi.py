"""Administrator+Hisobchi KPI'si (buyurtmachi so'rovi, 2026-12-10).

Oyiga ikki xil voqea sanaladi (filial bo'yicha), har biri HAR BIR shu rolli xodimga to'liq summada yoziladi (kim kiritganidan qat'i nazar):
- **birinchi to'lov** — lid orqali kelgan talaba umrida birinchi marta pul to'lagan (summa > 0; oy — to'lov sanasi bo'yicha). AppSheet'dan ko'chgan
  shartnomasi bor eski o'quvchilar sanalmaydi (ularning eski to'lovlari tizimda yo'q);
- **Instagram shartnomasi** — «Lidga qo'shish» bilan bog'langan Instagram/Facebook lidining talabasiga lid tushgandan keyin tuzilgan birinchi shartnoma
  (oy — shartnoma kiritilgan sana).
Menejer voqeani chiqarib tashlashi mumkin (`AdminKPIExclusion`). Summalar saqlanmaydi, har safar hisoblanadi: to'lov/shartnoma o'chsa o'zi kamayadi."""

import datetime
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Min
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.accounts.models import User
from apps.core import audit
from apps.core.models import Status
from apps.core.permissions import role_code
from apps.core.roles import RoleCode
from apps.core.services import soft_delete
from apps.crm.models import InboxLead, Lead, Student
from apps.education.models import Contract
from apps.finance.models import Payment
from apps.references.models import Branch

from .models import AdminKPIExclusion, AdminKPIRate, SalaryAssignment

ZERO = Decimal(0)
PAYMENT, INSTAGRAM = AdminKPIExclusion.Kind.PAYMENT, AdminKPIExclusion.Kind.INSTAGRAM
AD_KINDS = (InboxLead.Kind.INSTAGRAM, InboxLead.Kind.FACEBOOK)


def eligible(user):
    return role_code(user) == RoleCode.ADMINISTRATOR_HISOBCHI


def _bounds(year, month):
    start = datetime.date(year, month, 1)
    return start, (start + datetime.timedelta(days=32)).replace(day=1)


def rate_for(branch_id, year, month):
    return AdminKPIRate.objects.filter(branch_id=branch_id, effective_from__lte=datetime.date(year, month, 1)).order_by("-effective_from").first()


def _first_payments(branch_id, year, month):
    """[(student_id, sana)] — shu oyda birinchi marta to'lagan lid talabalari."""
    start, end = _bounds(year, month)
    paid = Payment.objects.filter(amount__gt=0, contract__is_deleted=False)
    ids = set(paid.filter(branch_id=branch_id, date__gte=start, date__lt=end).values_list("contract__student_id", flat=True))
    if not ids:
        return []
    ids &= set(Lead.objects.filter(branch_id=branch_id, student_id__in=ids).values_list("student_id", flat=True))
    ids -= set(Contract.objects.filter(student_id__in=ids, legacy_id__isnull=False).exclude(legacy_id="").values_list("student_id", flat=True))
    first = paid.filter(contract__student_id__in=ids).order_by().values("contract__student_id").annotate(d=Min("date"))
    return [(r["contract__student_id"], r["d"]) for r in first if start <= r["d"] < end]


def _instagram_contracts(branch_id, year, month):
    """[(student_id, sana)] — reklama lididan keyin birinchi shartnomasi shu oyda kiritilgan talabalar."""
    start, end = _bounds(year, month)
    received = {}  # talaba → eng birinchi reklama lidi tushgan vaqt
    items = InboxLead.objects.filter(branch_id=branch_id, kind__in=AD_KINDS, status=InboxLead.Status.LINKED, lead__isnull=False)
    for student_id, at in items.values_list("lead__student_id", "received_at"):
        received[student_id] = min(at, received.get(student_id, at))
    first = {}
    for student_id, at in Contract.objects.filter(student_id__in=received, branch_id=branch_id).order_by("created_at").values_list("student_id", "created_at"):
        if at >= received[student_id]:
            first.setdefault(student_id, timezone.localtime(at).date())
    return [(s, d) for s, d in first.items() if start <= d < end]


def events(branch_id, year, month):
    """Shu oy voqealari: [{kind, student, date, excluded}] (chiqarilganlari belgisi bilan)."""
    excluded = set(AdminKPIExclusion.objects.filter(branch_id=branch_id).values_list("kind", "student_id"))
    rows = [(PAYMENT, s, d) for s, d in _first_payments(branch_id, year, month)]
    rows += [(INSTAGRAM, s, d) for s, d in _instagram_contracts(branch_id, year, month)]
    return [{"kind": k, "student": s, "date": d, "excluded": (k, s) in excluded} for k, s, d in sorted(rows, key=lambda r: (r[2], r[0]))]


def _sum(rate, rows):
    price = {PAYMENT: rate.first_payment, INSTAGRAM: rate.instagram}
    return sum((price[r["kind"]] for r in rows if not r["excluded"]), ZERO)


def amount(branch_id, year, month, cache=None):
    """Shu oyda BIR xodimga yoziladigan Administrator KPI summasi (stavka yo'q bo'lsa 0)."""
    key = (branch_id, year, month)
    if cache is not None and key in cache:
        return cache[key]
    rate = rate_for(branch_id, year, month)
    value = _sum(rate, events(branch_id, year, month)) if rate else ZERO
    if cache is not None:
        cache[key] = value
    return value


def month_report(branch, year, month):
    rate = rate_for(branch.pk, year, month)
    rows = events(branch.pk, year, month) if rate else []
    names = dict((s.pk, s.full_name) for s in Student.objects.filter(pk__in=[r["student"] for r in rows]))
    comments = {(e.kind, e.student_id): e.comment for e in AdminKPIExclusion.objects.filter(branch=branch)}
    price = {PAYMENT: rate.first_payment, INSTAGRAM: rate.instagram} if rate else {}
    return {
        "month": f"{year}-{month:02d}",
        "rate": {"fixed": rate.fixed, "first_payment": rate.first_payment, "instagram": rate.instagram,
                 "effective_from": f"{rate.effective_from:%Y-%m}"} if rate else None,
        "events": [{"kind": r["kind"], "kind_label": AdminKPIExclusion.Kind(r["kind"]).label, "student": str(r["student"]), "student_name": names.get(r["student"], "—"),
                    "date": r["date"], "amount": price[r["kind"]], "excluded": r["excluded"], "comment": comments.get((r["kind"], r["student"]), "")} for r in rows],
        "counts": {k: sum(1 for r in rows if r["kind"] == k and not r["excluded"]) for k in (PAYMENT, INSTAGRAM)},
        "total": _sum(rate, rows) if rate else ZERO,
    }


@transaction.atomic
def save_rate(user, branch, month, data):
    """Shu oydan amal qiladigan stavka (bor bo'lsa yangilanadi). O'tgan oylar o'zgarmaydi — faqat joriy yoki kelasi oy."""
    if month < timezone.localdate().replace(day=1):
        raise ValidationError({"month": "O'tgan oy stavkasini o'zgartirib bo'lmaydi — joriy yoki kelasi oyni tanlang"})
    values = {}
    for k in ("fixed", "first_payment", "instagram"):
        try:
            values[k] = Decimal(str(data.get(k)))
        except (InvalidOperation, TypeError):
            raise ValidationError({k: "Summani kiriting"}) from None
        if not 0 <= values[k] <= Decimal("100000000") or values[k] != values[k].to_integral_value():
            raise ValidationError({k: "Butun so'mda, 0 dan 100 000 000 gacha"})
    rate = AdminKPIRate.objects.filter(branch=branch, effective_from=month).first()
    if rate:
        before = audit.snapshot(rate)
        for k, v in values.items():
            setattr(rate, k, v)
        rate.updated_by = user
        rate.save()
        audit.log_update(user, rate, before)
    else:
        rate = AdminKPIRate.objects.create(branch=branch, effective_from=month, **values, created_by=user, updated_by=user)
        audit.log_create(user, rate)
    return rate


@transaction.atomic
def set_excluded(user, branch, kind, student_id, excluded, comment=""):
    if kind not in AdminKPIExclusion.Kind.values:
        raise ValidationError({"kind": "Noto'g'ri tur"})
    student = Student.objects.filter(pk=student_id, branch=branch).first() if student_id else None
    if not student:
        raise ValidationError({"student": "Talaba topilmadi"})
    row = AdminKPIExclusion.objects.filter(branch=branch, kind=kind, student=student).first()
    if excluded and not row:
        if not comment.strip():
            raise ValidationError({"comment": "Sababini yozing"})
        row = AdminKPIExclusion.objects.create(branch=branch, kind=kind, student=student, comment=comment.strip()[:200], created_by=user, updated_by=user)
        audit.log_create(user, row)
    elif not excluded and row:
        soft_delete(row, user, check_usage=False)


@transaction.atomic
def ensure_month(year, month, actor=None):
    """Stavkasi bor filiallarda har bir faol Administrator+Hisobchiga shu oy oyligini ochadi (bor yoki menejer o'chirgan bo'lsa — tegmaydi)."""
    created = 0
    for branch in Branch.objects.filter(status=Status.ACTIVE):
        rate = rate_for(branch.pk, year, month)
        if not rate:
            continue
        staff = User.objects.filter(role__code=RoleCode.ADMINISTRATOR_HISOBCHI, employment_status=User.Employment.ACTIVE, branches=branch)
        for u in staff:
            if SalaryAssignment.all_objects.filter(branch=branch, user=u, year=year, month=month).exists():
                continue
            a = SalaryAssignment.objects.create(branch=branch, user=u, year=year, month=month, fixed=rate.fixed, admin_kpi_on=True, created_by=actor, updated_by=actor)
            audit.log_create(actor, a, detail="Administrator KPI stavkasidan avtomatik")
            created += 1
    return created
