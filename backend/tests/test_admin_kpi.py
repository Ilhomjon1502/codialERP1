"""Administrator+Hisobchi KPI'si: birinchi to'lov va Instagram shartnomasi (payroll/admin_kpi.py)."""

import datetime

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.crm import inbox
from apps.crm.models import InboxLead, Lead, Student
from apps.education.models import Contract
from apps.finance.models import Payment
from apps.payroll import admin_kpi, services
from apps.payroll.models import AdminKPIRate, SalaryAssignment
from apps.references.models import LeadSource
from tests.test_finance import fin  # noqa: F401 — fixture

pytestmark = pytest.mark.django_db

TODAY = timezone.localdate()
MONTH = TODAY.replace(day=1)
YM = f"{MONTH:%Y-%m}"


@pytest.fixture
def world(fin, make_user):  # noqa: F811
    branch, base = fin["branch"], fin["contract"]
    AdminKPIRate.objects.create(branch=branch, effective_from=MONTH, fixed=1_500_000, first_payment=20_000, instagram=15_000)
    admins = [fin["cashier"] if "cashier" in fin else make_user("ADMINISTRATOR_HISOBCHI"), make_user("ADMINISTRATOR_HISOBCHI")]
    source = LeadSource.objects.create(name="Instagram")
    counter = iter(range(100, 200))

    def student(*, lead=True, imported=False):
        i = next(counter)
        st = Student.objects.create(branch=branch, first_name=f"Talaba{i}", last_name="Karimov", phone1=f"905000{i}")
        c = Contract.objects.create(branch=branch, student=st, course=base.course, group=base.group, number=i, start_date=TODAY, legacy_id=f"old{i}" if imported else None)
        real = Lead.objects.create(branch=branch, student=st, source=source, course=base.course, status="5") if lead else None
        return st, c, real

    def pay(c, amount=500_000, date=None):
        return Payment.objects.create(branch=branch, contract=c, group=base.group, number=next(counter), date=date or TODAY, amount=amount)

    def instagram(real, received=None):
        i = next(counter)
        it, _ = inbox.add("Instagram", phone=f"906000{i}", name="Reklama", external_id=f"l:ak{i}", received_at=received or timezone.now() - datetime.timedelta(days=1))
        InboxLead.objects.filter(pk=it.pk).update(status="linked", lead=real)

    return {"branch": branch, "boss": fin["boss"], "admins": admins, "student": student, "pay": pay, "instagram": instagram}


def _fill(w):
    """2 ta birinchi to'lov (biri Instagramdan) va 1 ta Instagram shartnomasi; qolganlari sanalmaydi."""
    st1, c1, l1 = w["student"]()
    w["pay"](c1)
    w["pay"](c1)  # ikkinchi to'lov — sanalmaydi
    w["instagram"](l1)
    st2, c2, _ = w["student"]()
    w["pay"](c2)
    _, c3, _ = w["student"](lead=False)  # lidsiz talaba
    w["pay"](c3)
    _, c4, _ = w["student"](imported=True)  # AppSheet'dan ko'chgan eski o'quvchi
    w["pay"](c4)
    _, c5, _ = w["student"]()
    w["pay"](c5, amount=0)  # faqat chegirma
    _, c6, _ = w["student"]()
    w["pay"](c6, date=MONTH - datetime.timedelta(days=3))  # birinchi to'lovi o'tgan oyda
    w["pay"](c6)
    _, _, l7 = w["student"]()
    w["instagram"](l7, received=timezone.now() + datetime.timedelta(days=1))  # shartnoma reklamadan oldin
    return st1, st2


def test_events_and_amount(world):
    _fill(world)
    r = admin_kpi.month_report(world["branch"], MONTH.year, MONTH.month)
    assert r["counts"] == {"payment": 2, "instagram": 1} and r["total"] == 55_000
    prev = MONTH - datetime.timedelta(days=1)
    assert admin_kpi.amount(world["branch"].pk, prev.year, prev.month) == 0  # stavka amal qilmagan oy


def test_each_admin_gets_full_amount_in_salary(world, make_user):
    _fill(world)
    boss = world["boss"]
    rows = [services.save_assignment(boss, {"branch": world["branch"], "user": u, "year": MONTH.year, "month": MONTH.month, "fixed": 1_500_000}) for u in world["admins"]]
    teacher = make_user("USTOZ")
    other = services.save_assignment(boss, {"branch": world["branch"], "user": teacher, "year": MONTH.year, "month": MONTH.month, "fixed": 100})
    computed = services.compute(SalaryAssignment.objects.filter(pk__in=[a.pk for a in [*rows, other]]))
    by_user = {a.user_id: a for a in computed}
    for u in world["admins"]:
        assert (by_user[u.pk].akpi, by_user[u.pk].total) == (55_000, 1_555_000)
    assert (by_user[teacher.pk].akpi, by_user[teacher.pk].total) == (0, 100)
    assert SalaryAssignment.objects.get(pk=rows[0].pk).admin_kpi == 55_000  # AI view'si uchun nusxa
    services.save_assignment(boss, {"admin_kpi_on": False}, instance=SalaryAssignment.objects.get(pk=rows[0].pk))  # menejer o'chirib qo'ydi
    assert services.compute([SalaryAssignment.objects.get(pk=rows[0].pk)])[0].total == 1_500_000


def test_manager_excludes_and_restores(world):
    st1, _ = _fill(world)
    branch, boss = world["branch"], world["boss"]
    with pytest.raises(ValidationError):
        admin_kpi.set_excluded(boss, branch, "payment", st1.pk, True)  # sababsiz
    admin_kpi.set_excluded(boss, branch, "payment", st1.pk, True, "qaytib kelgan o'quvchi")
    r = admin_kpi.month_report(branch, MONTH.year, MONTH.month)
    assert r["total"] == 35_000 and r["counts"] == {"payment": 1, "instagram": 1}
    assert [e["comment"] for e in r["events"] if e["excluded"]] == ["qaytib kelgan o'quvchi"]
    admin_kpi.set_excluded(boss, branch, "payment", st1.pk, False)
    assert admin_kpi.amount(branch.pk, MONTH.year, MONTH.month) == 55_000


def test_ensure_month_creates_once_and_respects_delete(world):
    n = admin_kpi.ensure_month(MONTH.year, MONTH.month)
    assert n >= 2 and admin_kpi.ensure_month(MONTH.year, MONTH.month) == 0
    a = SalaryAssignment.objects.get(user=world["admins"][1], year=MONTH.year, month=MONTH.month)
    assert (a.fixed, a.admin_kpi_on) == (1_500_000, True)
    services.delete_assignment(world["boss"], a)
    assert admin_kpi.ensure_month(MONTH.year, MONTH.month) == 0  # o'chirilgani qayta ochilmaydi


def test_copy_previous_month_uses_rate_for_admins(world):
    boss, u = world["boss"], world["admins"][0]
    prev = MONTH - datetime.timedelta(days=1)
    SalaryAssignment.objects.create(branch=world["branch"], user=u, year=prev.year, month=prev.month, fixed=1_800_000)
    services.copy_previous_month(boss, world["branch"], MONTH.year, MONTH.month)
    a = SalaryAssignment.objects.get(user=u, year=MONTH.year, month=MONTH.month)
    assert (a.fixed, a.admin_kpi_on) == (1_500_000, True)


def test_api_permissions_rate_and_exclude(api, world, make_user):
    _fill(world)
    boss, admin = api(world["boss"]), api(world["admins"][0])
    url = f"/api/v1/salary-assignments/admin-kpi/?month={YM}"
    assert api(make_user("USTOZ")).get(url).status_code == 403
    d = admin.get(url).json()
    assert d["total"] == 55000 and len(d["events"]) == 3 and d["rate"]["first_payment"] == 20000
    body = {"month": YM, "fixed": 1_600_000, "first_payment": 25_000, "instagram": 15_000}
    assert admin.post("/api/v1/salary-assignments/admin-kpi-rate/", body, format="json").status_code == 403
    past = {**body, "month": f"{MONTH - datetime.timedelta(days=1):%Y-%m}"}
    assert boss.post("/api/v1/salary-assignments/admin-kpi-rate/", past, format="json").status_code == 400
    r = boss.post("/api/v1/salary-assignments/admin-kpi-rate/", body, format="json")
    assert r.status_code == 200 and r.json()["total"] == 65000 and AdminKPIRate.objects.count() == 1
    ev = next(e for e in r.json()["events"] if e["kind"] == "instagram")
    ex = {"month": YM, "kind": "instagram", "student": ev["student"], "excluded": True, "comment": "xato bog'langan"}
    assert admin.post("/api/v1/salary-assignments/admin-kpi-exclude/", ex, format="json").status_code == 403
    assert boss.post("/api/v1/salary-assignments/admin-kpi-exclude/", ex, format="json").json()["total"] == 50000
