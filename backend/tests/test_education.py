"""M3: guruhlar, shartnomalar, davomat, qarz va KPI (CLAUDE.md 7.4, 8, 9)."""

import datetime
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.core.models import AuditLog
from apps.crm.models import Lead, Student
from apps.education import calc
from apps.education.models import Attendance, Contract, Group, MakeupRequest
from apps.payroll.models import KPIRate
from apps.references.models import Course, CoursePrice, DayPattern, LeadSource, LessonFrequency, LessonTime, Room

pytestmark = pytest.mark.django_db

TODAY = timezone.localdate()
MONTH = TODAY.replace(day=1)
PREV = (MONTH - datetime.timedelta(days=1)).replace(day=1)


@pytest.fixture
def world(branch, make_user):
    course = Course.objects.create(name="Frontend")
    course.branches.set([branch])
    every_day = DayPattern.objects.create(name="", weekdays=[1, 2, 3, 4, 5, 6, 7])
    other_wd = (TODAY.isoweekday() % 7) + 1
    not_today = DayPattern.objects.create(name="", weekdays=[other_wd])
    time = LessonTime.objects.create(branch=branch, start_time="14:00", end_time="16:00")
    room = Room.objects.create(branch=branch, name="1-xona", capacity=4)
    CoursePrice.objects.create(branch=branch, course=course, effective_from=PREV, price=600000)
    for m in (PREV, MONTH):
        f = LessonFrequency.objects.create(branch=branch, day_pattern=every_day, year=m.year, month=m.month, frequency=12, status="Tasdiqlangan")
        f.courses.set([course])
    teacher = make_user("USTOZ")
    supporter = make_user("YORDAMCHI")
    group = Group.objects.create(branch=branch, course=course, day_pattern=every_day, time=time, teacher=teacher, supporter=supporter, room=room,
                                 start_date=PREV, number=1)
    students = [Student.objects.create(branch=branch, first_name=f"Talaba{i}", last_name="Aliyev", phone1=f"90000000{i}") for i in range(3)]
    contracts = [Contract.objects.create(branch=branch, student=s, course=course, group=group, number=i + 1, start_date=PREV) for i, s in enumerate(students)]
    return {"course": course, "pattern": every_day, "not_today": not_today, "time": time, "room": room, "teacher": teacher, "supporter": supporter,
            "group": group, "students": students, "contracts": contracts, "branch": branch}


def rate(w, user, role_type, kind="O'zgarmas", fixed=0, percent=0, month=PREV):
    return KPIRate.objects.create(branch=w["branch"], user=user, role_type=role_type, course=w["course"], effective_from=month, type=kind,
                                  fixed_amount=fixed, percent=percent)


def take(c, w, marks=None, date=TODAY, **extra):
    body = {"group": str(w["group"].pk), "date": date.isoformat(), **extra}
    if marks is not None:
        body["marks"] = [{"contract": str(ct.pk), "status": st, **({"comment": cm} if cm else {})} for ct, st, cm in marks]
    return c.post("/api/v1/attendance/take/", body, format="json")


# ------------------------------------------------------------------ hisob-kitob (8.2, 8.3)

def test_debt_and_kpi_formulas(api, make_user, world):
    w = world
    rate(w, w["teacher"], "USTOZ", fixed=120000)
    rate(w, w["supporter"], "YORDAMCHI", kind="Foiz", percent=30)
    r = take(api(w["teacher"]), w, [(w["contracts"][0], "1", ""), (w["contracts"][1], "X", "")])
    assert r.status_code == 200, r.content
    r = take(api(make_user("ADMINISTRATOR")), w, [(w["contracts"][2], "0", "kasal")])  # Sababli — administrator (ustoz qo'ya olmaydi)
    assert r.status_code == 200, r.content
    rows = {a.contract_id: a for a in Attendance.objects.all()}
    came, absent, excused = (rows[c.pk] for c in w["contracts"])
    assert came.student_debt == 50000 and absent.student_debt == 50000 and excused.student_debt == 50000  # dars bo'ldimi — qarz yoziladi
    assert came.teacher_kpi == 10000 and excused.teacher_kpi == 10000 and absent.teacher_kpi == 0  # besabab — KPI yo'q
    assert came.supporter_kpi == 15000  # 30% × 600 000 / 12
    assert came.supporter_id == w["supporter"].pk and came.contact_status == "" and absent.contact_status == "Bog'lanishga"


def test_grant_nofaol_rounding_and_missing_frequency(world):
    w = world
    c0 = w["contracts"][0]
    c0.type = "Grant"
    c0.save()
    a = Attendance(branch=w["branch"], group=w["group"], course=w["course"], contract=c0, day_pattern=w["pattern"], date=TODAY, status="1", teacher=w["teacher"])
    calc.calculate(a)
    assert a.student_debt == 0 and a.teacher_kpi == 0
    LessonFrequency.objects.filter(year=MONTH.year, month=MONTH.month).update(frequency=7)
    b = Attendance(branch=w["branch"], group=w["group"], course=w["course"], contract=w["contracts"][1], day_pattern=w["pattern"], date=TODAY, status="1", teacher=w["teacher"])
    calc.calculate(b)
    assert b.student_debt in (Decimal(85714), Decimal(85715))  # 600 000 / 7 = 85 714,28 — darsga qarab 1 so'm farq
    assert b.student_debt == calc.lesson_share(600000, 7, TODAY.day)  # har kuni dars: tartib raqami = oyning kuni
    assert b.calc_note == calc.NOTE_NO_RATE and b.teacher_kpi == 0
    b.status = "-"
    calc.calculate(b)
    assert b.student_debt == 0
    LessonFrequency.objects.update(status="Taklif")
    b.status = "1"
    calc.calculate(b)
    assert b.student_debt is None and b.teacher_kpi is None and calc.NOTE_NO_FREQ in b.calc_note  # «hisoblanmagan», 0 emas


def test_recalculation_on_frequency_price_and_contract_type(api, make_user, world):
    w = world
    take(api(w["teacher"]), w, [(c, "1", "") for c in w["contracts"]])
    f = LessonFrequency.objects.get(year=MONTH.year, month=MONTH.month)
    f.status = "Taklif"
    f.save()
    call_command("recalculate", month=f"{MONTH:%Y-%m}")
    assert Attendance.objects.filter(student_debt__isnull=True).count() == 3
    bm = api(make_user("BOSH_MENEJER"))
    assert bm.post(f"/api/v1/lesson-frequencies/{f.pk}/approve/").status_code == 200
    assert set(Attendance.objects.values_list("student_debt", flat=True)) == {Decimal(50000)}
    r = bm.post("/api/v1/course-prices/", {"branch": str(w["branch"].pk), "course": str(w["course"].pk), "effective_from": f"{MONTH:%Y-%m}", "price": 720000}, format="json")
    assert r.status_code in (200, 201)
    assert set(Attendance.objects.values_list("student_debt", flat=True)) == {Decimal(60000)}
    c0 = w["contracts"][0]
    assert bm.patch(f"/api/v1/contracts/{c0.pk}/", {"type": "Grant"}, format="json").status_code == 200
    assert Attendance.objects.get(contract=c0).student_debt == 0
    assert AuditLog.objects.filter(model="Shartnoma", detail__contains="qayta hisoblandi").exists()


# ------------------------------------------------------------------ guruhlar

def test_group_create_number_and_rules(api, make_user, world):
    w = world
    adm = api(make_user("ADMINISTRATOR"))
    body = {"course": str(w["course"].pk), "pattern": str(w["pattern"].pk), "time": str(w["time"].pk), "teacher": str(w["teacher"].pk),
            "room": str(w["room"].pk), "start": TODAY.isoformat()}
    r = adm.post("/api/v1/groups/", body, format="json")
    assert r.status_code == 201, r.content
    assert r.json()["number"] == 2 and r.json()["name"] == "Frontend / #2" and r.json()["status"] == "Faol"
    assert adm.post("/api/v1/groups/", {**body, "end": TODAY.isoformat()}, format="json").json()["end"] == ["Boshlanish sanadan kichik bo'lolmaydi!"]
    assert adm.post("/api/v1/groups/", {**body, "teacher": str(w["supporter"].pk)}, format="json").status_code == 400
    assert adm.post("/api/v1/groups/", {**body, "supporter": str(w["teacher"].pk)}, format="json").status_code == 400
    other = Course.objects.create(name="Backend")
    other.branches.set([w["branch"]])
    gid = r.json()["id"]
    assert api(make_user("BOSH_MENEJER")).patch(f"/api/v1/groups/{gid}/", {"course": str(other.pk)}, format="json").status_code == 403
    assert api(make_user("ADMIN")).patch(f"/api/v1/groups/{gid}/", {"course": str(other.pk)}, format="json").status_code == 200
    # shartnomasi bor guruhda kurs o'zgarmaydi
    assert api(make_user("ADMIN")).patch(f"/api/v1/groups/{w['group'].pk}/", {"course": str(other.pk)}, format="json").status_code == 400


def test_group_close_with_inactive_supporter(api, make_user, world):
    """Ishdan ketgan yordamchisi bor guruhni yopish (end sanasi) mumkin; yangi tayinlash esa mumkin emas."""
    w = world
    sup = w["supporter"]
    g = w["group"]
    g.supporter = sup
    g.save()
    sup.employment_status = sup.Employment.LEFT
    sup.save()
    bm = api(make_user("BOSH_MENEJER"))
    r = bm.patch(f"/api/v1/groups/{g.pk}/", {"end": (TODAY + datetime.timedelta(days=30)).isoformat()}, format="json")
    assert r.status_code == 200, r.content
    # boshqa ishdan ketgan xodimni yangi yordamchi qilib bo'lmaydi
    g2 = bm.post("/api/v1/groups/", {"course": str(w["course"].pk), "pattern": str(w["pattern"].pk), "time": str(w["time"].pk),
                                      "teacher": str(w["teacher"].pk), "room": str(w["room"].pk), "start": TODAY.isoformat(),
                                      "supporter": str(sup.pk)}, format="json")
    assert g2.status_code == 400


def test_group_status_fill_and_teacher_scope(api, make_user, world):
    w = world
    d = api(make_user("BOSH_MENEJER")).get("/api/v1/groups/?status=Faol").json()
    assert len(d) == 1 and d[0]["fill"] == {"n": 3, "cap": 4, "pct": 0.75, "free": 1, "label": "O'rtacha", "cls": "orange"}
    stranger = make_user("USTOZ")
    assert api(stranger).get("/api/v1/groups/").json() == []
    assert len(api(w["supporter"]).get("/api/v1/groups/").json()) == 1
    assert api(stranger).get("/api/v1/contracts/").json()["count"] == 0
    assert api(w["teacher"]).get("/api/v1/contracts/").json()["count"] == 3


# ------------------------------------------------------------------ shartnomalar

def test_contract_create_rules(api, make_user, world):
    w = world
    adm = api(make_user("ADMINISTRATOR"))
    st = Student.objects.create(branch=w["branch"], first_name="Yangi", last_name="Talaba", phone1="911111111")
    body = {"student": str(st.pk), "course": str(w["course"].pk), "group": str(w["group"].pk), "start": TODAY.isoformat()}
    assert adm.post("/api/v1/contracts/", {**body, "type": "Grant"}, format="json").status_code == 403
    assert adm.post("/api/v1/contracts/", {**body, "end": TODAY.isoformat()}, format="json").json()["stop_reason"]
    r = adm.post("/api/v1/contracts/", body, format="json")
    assert r.status_code == 201, r.content
    assert r.json()["number"] == 4 and r.json()["type"] == "Pullik" and r.json()["status"] == "Faol" and r.json()["name"] == "Yangi Talaba №4"
    assert adm.post("/api/v1/contracts/", body, format="json").json()["group"] == ["Bu talabaning shu guruhda faol shartnomasi bor"]
    other = Course.objects.create(name="Backend")
    other.branches.set([w["branch"]])
    assert adm.post("/api/v1/contracts/", {**body, "course": str(other.pk)}, format="json").status_code == 400
    # yopish: sabab bilan
    cid = r.json()["id"]
    closed = adm.patch(f"/api/v1/contracts/{cid}/", {"end": (TODAY - datetime.timedelta(days=1)).isoformat(), "stop_reason": "Moliyaviy qiyinchilik"}, format="json")
    assert closed.status_code == 400  # tugash < boshlanish
    ok = adm.patch(f"/api/v1/contracts/{cid}/", {"end": TODAY.isoformat(), "stop_reason": "Moliyaviy qiyinchilik"}, format="json")
    assert ok.status_code == 200 and ok.json()["stop_reason"] == "Moliyaviy qiyinchilik"


def test_contract_balance_debtors_and_detail(api, make_user, world):
    w = world
    take(api(w["teacher"]), w, [(w["contracts"][0], "1", ""), (w["contracts"][1], "X", "")])
    Contract.objects.filter(pk=w["contracts"][2].pk).update(opening_balance=-20000)
    bm = api(make_user("BOSH_MENEJER"))
    d = bm.get("/api/v1/debtors/").json()
    assert d["count"] == 2 and d["total"] == 100000
    detail = bm.get(f"/api/v1/contracts/{w['contracts'][0].pk}/").json()
    assert detail["charged"] == 50000 and detail["balance"] == 50000 and len(detail["attendance"]) == 1
    assert api(make_user("USTOZ")).get("/api/v1/debtors/").status_code == 403
    lst = bm.get("/api/v1/contracts/?status=Faol&search=talaba1").json()
    assert lst["count"] == 1 and lst["results"][0]["balance"] == 50000


# ------------------------------------------------------------------ davomat olish

def test_take_rules_for_teacher(api, make_user, world):
    w = world
    t = api(w["teacher"])
    c0 = w["contracts"][0]
    assert take(api(make_user("USTOZ")), w, [(c0, "1", "")]).json()["group"] == ["Guruh topilmadi"]  # boshqa ustozga guruh ko'rinmaydi
    assert take(t, w, [(c0, "1", "")], date=TODAY - datetime.timedelta(days=1)).json()["date"] == ["Faqat bugunga davomat olish mumkin, xolos"]
    assert take(t, w, [(c0, "1", "")], date=TODAY + datetime.timedelta(days=1)).json()["date"] == ["Kelajak sana bilan davomat olib bo'lmaydi"]
    assert take(t, w, [(c0, "-", "")]).status_code == 403  # Nofaol — faqat menejerlar
    assert take(t, w, [(c0, "0", "kasal")]).status_code == 403  # ustoz faqat Keldi yoki Besabab (buyurtmachi qarori 2026-10-14)
    assert take(api(make_user("ADMINISTRATOR")), w, [(c0, "0", "")]).json()["comment"] == ["Sababli bo'lsa, sababini yozing"]
    assert sorted(t.get(f"/api/v1/attendance/take/?group={w['group'].pk}&date={TODAY}").json()["allowed"]) == ["1", "X"]
    assert take(api(w["supporter"]), w, [(c0, "1", "")]).status_code == 403  # yordamchi davomat olmaydi
    r = take(t, w, all=True)
    assert r.status_code == 200 and sum(1 for x in r.json()["rows"] if x["att"]) == 3
    assert take(t, w, [(c0, "X", "")]).status_code == 200  # bugungi belgini o'zgartirish mumkin
    assert Attendance.objects.get(contract=c0).status == "X" and Attendance.objects.count() == 3


def test_take_no_lesson_day_and_state(api, make_user, world):
    w = world
    g = w["group"]
    g.day_pattern = w["not_today"]
    g.save()
    s = api(make_user("BOSH_MENEJER")).get(f"/api/v1/attendance/take/?group={g.pk}&date={TODAY}").json()
    assert s["error"].startswith("Guruhning bu sanaga darsi yo'q") and s["rows"] == [] and s["nearest"]
    assert take(api(w["teacher"]), w, [(w["contracts"][0], "1", "")]).status_code == 400


def test_manager_past_dates_window_and_substitute(api, make_user, world):
    w = world
    rate(w, w["teacher"], "USTOZ", fixed=120000)
    sub = make_user("USTOZ")
    rate(w, sub, "USTOZ", fixed=240000)
    adm = api(make_user("ADMINISTRATOR"))
    c0, c1 = w["contracts"][:2]
    old = TODAY - datetime.timedelta(days=9)
    assert take(adm, w, [(c0, "1", "")], date=old).status_code == 403  # administrator — oxirgi 7 kun
    assert take(api(make_user("BOSH_MENEJER")), w, [(c0, "1", "")], date=old).status_code == 200
    r = take(adm, w, [(c1, "1", "")], date=TODAY - datetime.timedelta(days=2), sub_teacher=str(sub.pk))
    assert r.status_code == 200, r.content
    a = Attendance.objects.get(contract=c1)
    assert a.teacher_id == sub.pk and a.teacher_kpi == 20000  # KPI darsni o'tgan o'rindoshga
    assert take(api(make_user("FILIAL_MENEJERI")), w, [(c1, "1", "")], sub_teacher=str(sub.pk)).status_code == 403
    assert take(adm, w, [(c1, "1", "")], sub_teacher=str(w["teacher"].pk)).status_code == 400  # o'z ustozi o'rindosh emas


def test_administrator_accountant_edits_attendance_without_window(api, make_user, world):
    w = world
    ah = api(make_user("ADMINISTRATOR_HISOBCHI"))
    old = TODAY - datetime.timedelta(days=20)
    c0 = w["contracts"][0]
    assert take(ah, w, [(c0, "1", "")], date=old).status_code == 200  # muddatsiz (oddiy administrator uchun 7 kun)
    assert take(ah, w, [(c0, "X", "")], date=old).status_code == 200  # qayta tahrirlash
    assert take(ah, w, [(c0, "-", "")], date=old).status_code == 200  # Nofaol ham qo'ya oladi
    assert Attendance.objects.get(contract=c0, date=old).status == "-"
    assert take(api(make_user("ADMINISTRATOR")), w, [(c0, "1", "")], date=old).status_code == 403


def test_inactive_contract_attendance_row_editable_by_bm_and_accountant(api, make_user, world):
    """Shartnomasi tugagan (nofaol) talabaning mavjud davomat qatorini Bosh menejer va Adm+Hisobchi tahrirlaydi; boshqalar — yo'q."""
    w = world
    c0 = w["contracts"][0]
    day = TODAY - datetime.timedelta(days=5)
    bm = api(make_user("BOSH_MENEJER"))
    assert take(bm, w, [(c0, "1", "")], date=day).status_code == 200
    c0.end_date = day - datetime.timedelta(days=1)  # shartnoma shu sanadan oldin tugagan: talaba shu kuni nofaol
    c0.stop_reason = "Kursni tamomladi"
    c0.save()
    ah = api(make_user("ADMINISTRATOR_HISOBCHI"))
    assert take(bm, w, [(c0, "X", "")], date=day).status_code == 200
    assert Attendance.objects.get(contract=c0, date=day).status == "X"
    assert take(ah, w, [(c0, "-", "")], date=day).status_code == 200
    a = Attendance.objects.get(contract=c0, date=day)
    assert a.status == "-" and a.student_debt == 0  # qarz qayta hisoblandi
    assert take(api(make_user("ADMINISTRATOR")), w, [(c0, "1", "")], date=day).status_code == 400  # oddiy administrator — yo'q
    # Qatori yo'q sanaga nofaol talaba uchun yangi davomat yozilmaydi (bu tahrirlash emas)
    other = TODAY - datetime.timedelta(days=4)
    assert take(bm, w, [(c0, "1", "")], date=other).status_code == 400


def test_contact_status_and_absent_list(api, make_user, world):
    w = world
    take(api(w["teacher"]), w, [(w["contracts"][0], "X", ""), (w["contracts"][1], "1", "")])
    a = Attendance.objects.get(contract=w["contracts"][0])
    adm = api(make_user("ADMINISTRATOR"))
    assert adm.patch(f"/api/v1/attendance/{a.pk}/", {"contact": "Gaplashildi"}, format="json").json()["comment"] == ["«Gaplashildi» bo'lsa izoh majburiy"]
    r = adm.patch(f"/api/v1/attendance/{a.pk}/", {"contact": "Gaplashildi", "comment": "Kasal ekan"}, format="json")
    assert r.status_code == 200 and r.json()["contact"] == "Gaplashildi"
    lst = adm.get(f"/api/v1/attendance/?month={TODAY:%Y-%m}&status=X,0").json()
    assert lst["count"] == 1 and lst["results"][0]["student_name"].startswith("Talaba0")
    came = Attendance.objects.get(contract=w["contracts"][1])
    assert adm.patch(f"/api/v1/attendance/{came.pk}/", {"contact": "Tushib bo'lmadi"}, format="json").status_code == 400


def test_makeup_flow(api, make_user, world):
    w = world
    rate(w, w["teacher"], "USTOZ", fixed=120000)
    t = api(w["teacher"])
    take(t, w, [(w["contracts"][0], "X", ""), (w["contracts"][1], "1", "")])
    a = Attendance.objects.get(contract=w["contracts"][0])
    assert a.teacher_kpi == 0
    body = {"attendance": str(a.pk), "makeup_date": TODAY.isoformat(), "comment": "Shanba kuni o'tdim"}
    assert api(make_user("USTOZ")).post("/api/v1/makeups/", body, format="json").status_code == 400  # ko'rinmaydi
    came = Attendance.objects.get(contract=w["contracts"][1])
    assert t.post("/api/v1/makeups/", {**body, "attendance": str(came.pk)}, format="json").status_code == 400
    r = t.post("/api/v1/makeups/", body, format="json")
    assert r.status_code == 201, r.content
    assert t.post("/api/v1/makeups/", body, format="json").json()["detail"] == "Bu dars uchun so'rov allaqachon yuborilgan"
    mid = r.json()["id"]
    assert t.post(f"/api/v1/makeups/{mid}/approve/").status_code == 403  # ustoz o'zi tasdiqlamaydi
    fm = api(make_user("FILIAL_MENEJERI"))
    assert fm.post(f"/api/v1/makeups/{mid}/approve/").status_code == 200
    a.refresh_from_db()
    assert a.status == "0" and a.teacher_kpi == 10000 and "Dars yetkazildi" in a.comment
    assert MakeupRequest.objects.get().status == "Tasdiqlandi"
    assert fm.post(f"/api/v1/makeups/{mid}/reject/", {"reason": "x"}, format="json").status_code == 400


def test_makeup_deadline_previous_month_until_5th(api, world):
    from apps.education import services as edu

    d = datetime.date
    assert edu.makeup_window(d(2026, 12, 3)) == (d(2026, 11, 1), d(2026, 12, 5))  # noyabr darslari — 5-dekabrgacha
    assert edu.makeup_window(d(2026, 12, 5)) == (d(2026, 11, 1), d(2026, 12, 5))
    assert edu.makeup_window(d(2026, 12, 6)) == (d(2026, 12, 1), None)  # 6-dan boshlab faqat dekabr
    assert edu.makeup_window(d(2027, 1, 2))[0] == d(2026, 12, 1)  # yil almashganda ham
    w = world
    t = api(w["teacher"])
    take(t, w, [(w["contracts"][0], "X", "")])
    a = Attendance.objects.get(contract=w["contracts"][0])
    assert edu.open_makeups(w["teacher"]) == [{"month": f"{TODAY:%Y-%m}", "count": 1, "deadline": None}]
    assert t.get("/api/v1/attendance/summary/").json()["makeups_open"][0]["count"] == 1
    old = (PREV - datetime.timedelta(days=1)).replace(day=10)  # ikki oy oldingi dars — muddati o'tgan
    Attendance.objects.filter(pk=a.pk).update(date=old)
    r = t.post("/api/v1/makeups/", {"attendance": str(a.pk), "makeup_date": TODAY.isoformat(), "comment": "o'tdim"}, format="json")
    assert r.status_code == 400 and "muddati o'tgan" in r.json()["detail"]
    assert edu.open_makeups(w["teacher"]) == []


def test_makeup_reject_needs_reason(api, make_user, world):
    w = world
    take(api(w["teacher"]), w, [(w["contracts"][0], "X", "")])
    a = Attendance.objects.get()
    mid = api(w["teacher"]).post("/api/v1/makeups/", {"attendance": str(a.pk), "makeup_date": TODAY.isoformat(), "comment": "o'tdim"}, format="json").json()["id"]
    adm = api(make_user("ADMINISTRATOR"))
    assert adm.post(f"/api/v1/makeups/{mid}/reject/", {}, format="json").status_code == 400
    r = adm.post(f"/api/v1/makeups/{mid}/reject/", {"reason": "Tasdiqlanmadi"}, format="json")
    assert r.status_code == 200 and r.json()["status"] == "Rad etildi"
    a.refresh_from_db()
    assert a.status == "X"


def test_stats_summary_and_journal(api, make_user, world):
    w = world
    rate(w, w["teacher"], "USTOZ", fixed=120000)
    take(api(w["teacher"]), w, [(w["contracts"][0], "1", ""), (w["contracts"][1], "X", "")])
    take(api(make_user("ADMINISTRATOR")), w, [(w["contracts"][2], "0", "kasal")])
    bm = api(make_user("BOSH_MENEJER"))
    s = bm.get(f"/api/v1/attendance/stats/?month={TODAY:%Y-%m}").json()
    assert s["by_group"][0] == {"group": str(w["group"].pk), "n": 3, "came": 1, "sab": 1, "bes": 1}
    my = api(w["teacher"]).get("/api/v1/attendance/summary/").json()
    assert my["kpi"] == 20000 and my["rows"] == 3 and my["absent"] == 1
    j = bm.get(f"/api/v1/groups/{w['group'].pk}/journal/?month={TODAY:%Y-%m}").json()
    assert len(j["contracts"]) == 3 and j["marks"][str(w["contracts"][1].pk)][TODAY.isoformat()] == "X"
    assert TODAY.isoformat() in j["days"] and j["frequency"]["frequency"] == 12


# ------------------------------------------------------------------ lid → shartnoma

def test_lead_group_and_create_contract(api, make_user, world):
    w = world
    st = Student.objects.create(branch=w["branch"], first_name="Lid", last_name="Talaba", phone1="933333333", phone2="944444444")
    lead = Lead.objects.create(branch=w["branch"], student=st, source=LeadSource.objects.create(name="Instagram"), course=w["course"], status="4")
    adm = api(make_user("ADMINISTRATOR"))
    assert adm.post(f"/api/v1/leads/{lead.pk}/contract/").status_code == 400  # status 5 emas
    r = adm.patch(f"/api/v1/leads/{lead.pk}/", {"status": "5", "group": str(w["group"].pk), "demo_date": TODAY.isoformat()}, format="json")
    assert r.status_code == 200 and r.json()["group"] == str(w["group"].pk)
    assert adm.post(f"/api/v1/leads/{lead.pk}/contract/").json()["detail"].startswith("Avval talaba ma'lumotlarini")
    Student.objects.filter(pk=st.pk).update(birth_date=datetime.date(2010, 1, 1))
    r = adm.post(f"/api/v1/leads/{lead.pk}/contract/")
    assert r.status_code == 201, r.content
    c = Contract.objects.get(pk=r.json()["id"])
    assert c.group_id == w["group"].pk and c.start_date == TODAY and c.type == "Pullik"
    assert adm.get(f"/api/v1/leads/{lead.pk}/").json()["has_contract"] is True
    assert adm.post(f"/api/v1/leads/{lead.pk}/contract/").status_code == 400
    b = adm.get("/api/v1/leads/board/").json()
    assert b["contract_rate"] == 1
    assert adm.get("/api/v1/leads/stats/").json()["by_source"][0]["contracts"] == 1
    # shartnomasi bor talaba yangi lid uchun «bo'sh» ro'yxatda chiqmaydi
    ids = [s["id"] for s in adm.get("/api/v1/students/?free=1").json()["results"]]
    assert str(w["students"][0].pk) not in ids
    # boshqa kursning guruhi tanlanmaydi
    other = Course.objects.create(name="Backend")
    other.branches.set([w["branch"]])
    g2 = Group.objects.create(branch=w["branch"], course=other, day_pattern=w["pattern"], time=w["time"], teacher=w["teacher"], room=w["room"], start_date=TODAY, number=1)
    assert adm.patch(f"/api/v1/leads/{lead.pk}/", {"group": str(g2.pk)}, format="json").status_code == 400


def test_soft_delete_used_references_blocked(api, make_user, world):
    bm = api(make_user("BOSH_MENEJER"))
    assert bm.delete(f"/api/v1/day-patterns/{world['pattern'].pk}/").status_code == 409  # guruhda ishlatilgan


def test_query_counts(api, make_user, world, django_assert_max_num_queries):
    w = world
    take(api(w["teacher"]), w, all=True)
    bm = api(make_user("BOSH_MENEJER"))
    with django_assert_max_num_queries(10):
        assert bm.get("/api/v1/contracts/").json()["count"] == 3
    with django_assert_max_num_queries(10):
        assert bm.get(f"/api/v1/attendance/?month={TODAY:%Y-%m}").json()["count"] == 3
    with django_assert_max_num_queries(10):
        assert len(bm.get("/api/v1/groups/").json()) == 1
    with django_assert_max_num_queries(25):
        bm.get(f"/api/v1/attendance/take/?group={w['group'].pk}&date={TODAY}")


def test_administrator_can_stop_old_contract_within_30_days(api, make_user, world):
    c = world["contracts"][0]
    Contract.objects.filter(pk=c.pk).update(start_date=TODAY - datetime.timedelta(days=60))
    adm = api(make_user("ADMINISTRATOR"))
    assert adm.patch(f"/api/v1/contracts/{c.pk}/", {"comment": "x", "type": "Pullik", "start": (TODAY - datetime.timedelta(days=60)).isoformat()}, format="json").status_code == 403
    old = (TODAY - datetime.timedelta(days=31)).isoformat()
    r = adm.patch(f"/api/v1/contracts/{c.pk}/", {"end": old, "stop_reason": "Moliyaviy qiyinchilik"}, format="json")
    assert r.status_code == 400 and r.json()["end"] == ["Tugash sanasini oxirgi 30 kun ichida qo'yish mumkin"]
    ok = (TODAY - datetime.timedelta(days=30)).isoformat()
    r = adm.patch(f"/api/v1/contracts/{c.pk}/", {"end": ok, "stop_reason": "Moliyaviy qiyinchilik", "comment": "To'xtatildi"}, format="json")
    assert r.status_code == 200 and r.json()["status"] == "Nofaol"
    assert api(make_user("USTOZ")).patch(f"/api/v1/contracts/{c.pk}/", {"end": ok}, format="json").status_code in (403, 404)


def test_attendance_ledger_dates_filters_and_gaps(api, make_user, world):
    w = world
    take(api(w["teacher"]), w, [(w["contracts"][0], "1", ""), (w["contracts"][1], "X", "")])
    bm = api(make_user("BOSH_MENEJER"))
    ym = f"{TODAY:%Y-%m}"
    d = bm.get(f"/api/v1/attendance/dates/?month={ym}&course={w['course'].pk}").json()
    assert d["dates"] == [{"date": TODAY.isoformat(), "n": 2}] and d["totals"]["n"] == 2
    rows = bm.get(f"/api/v1/attendance/?month={ym}&group={w['group'].pk}&date={TODAY.isoformat()}&search=Talaba0").json()["results"]
    assert len(rows) == 1 and rows[0]["student_name"].startswith("Talaba0")
    # Davomat olinmagan sanalar: shartnoma bo'yicha — o'quvchining o'zi, guruh bo'yicha — hech kimga olinmagan kunlar
    gaps = bm.get(f"/api/v1/attendance/gaps/?month={ym}&contract={w['contracts'][2].pk}").json()["dates"]
    assert TODAY.isoformat() in gaps and len(gaps) == TODAY.day
    assert TODAY.isoformat() not in bm.get(f"/api/v1/attendance/gaps/?month={ym}&group={w['group'].pk}").json()["dates"]
    assert TODAY.isoformat() not in bm.get(f"/api/v1/attendance/gaps/?month={ym}&contract={w['contracts'][0].pk}").json()["dates"]


def test_contract_course_change_roles(api, make_user, world):
    """Shartnoma kursini Admin, Bosh menejer va Administrator+Hisobchi o'zgartiradi (2026-10-26); guruh yangi kursdan bo'lsin."""
    w = world
    other = Course.objects.create(name="Backend")
    other.branches.set([w["branch"]])
    g2 = Group.objects.create(branch=w["branch"], course=other, day_pattern=w["pattern"], time=w["time"], teacher=w["teacher"], room=w["room"],
                              start_date=PREV, number=1)
    body = {"course": str(other.pk), "group": str(g2.pk)}
    old = w["contracts"][0]
    assert api(make_user("BOSH_MENEJER")).patch(f"/api/v1/contracts/{old.pk}/", body, format="json").status_code == 200
    old.refresh_from_db()
    assert (old.course, old.group) == (other, g2)
    # kurs o'zgarsa guruh ham yangi kursdan bo'lishi shart
    assert api(make_user("BOSH_MENEJER")).patch(f"/api/v1/contracts/{w['contracts'][1].pk}/", {"course": str(other.pk)}, format="json").status_code == 400
    fresh = Contract.objects.create(branch=w["branch"], student=w["students"][2], course=w["course"], group=w["group"], number=9, start_date=TODAY)
    Contract.objects.filter(pk=w["contracts"][2].pk).delete()
    assert api(make_user("ADMINISTRATOR")).patch(f"/api/v1/contracts/{fresh.pk}/", body, format="json").status_code == 403
    assert api(make_user("ADMINISTRATOR_HISOBCHI")).patch(f"/api/v1/contracts/{fresh.pk}/", body, format="json").status_code == 200
    # Administrator+Hisobchi shartnomani boshlanishidan qancha vaqt o'tgan bo'lmasin tahrirlaydi (2026-11-04); oddiy Administrator uchun muddat 7 kun (roles.edit_days)
    assert api(make_user("ADMINISTRATOR_HISOBCHI")).patch(f"/api/v1/contracts/{w['contracts'][1].pk}/", body, format="json").status_code == 200


def test_prior_literacy_study_lookup(api, make_user, world):
    """Lid formasi: talaba avval Kompyuter savodxonligida o'qigan bo'lsa — manba standarti uchun aniqlanadi (ism va familiya bo'yicha, telefon bo'yicha emas)."""
    w = world
    w["course"].name = "Kompyuter savodxonligi"
    w["course"].save()
    st = w["students"][0]
    c = api(make_user("ADMINISTRATOR"))
    r = c.get(f"/api/v1/students/prior/?first_name={st.first_name}&last_name={st.last_name.upper()}").json()
    assert r["found"] is True and r["course"] == "Kompyuter savodxonligi" and r["student"].startswith(st.first_name)
    assert c.get(f"/api/v1/students/prior/?student={st.pk}").json()["found"] is True
    assert c.get("/api/v1/students/prior/?first_name=Boshqa&last_name=Odam").json() == {"found": False}
    assert c.get("/api/v1/students/prior/?first_name=Ab&last_name=Cd").json() == {"found": False}  # juda qisqa — qidirilmaydi
    assert c.get("/api/v1/students/prior/?student=xato").status_code == 400
    w["course"].name = "Frontend"
    w["course"].save()
    assert c.get(f"/api/v1/students/prior/?student={st.pk}").json() == {"found": False}


def test_rounding_remainder_is_not_debt(api, make_user, world):
    """10 so'mdan kam mayda qoldiq qarzdorlar ro'yxatiga kirmaydi."""
    w = world
    Contract.objects.filter(pk=w["contracts"][0].pk).update(opening_balance=4)
    Contract.objects.filter(pk=w["contracts"][1].pk).update(opening_balance=10)
    bm = api(make_user("BOSH_MENEJER"))
    ids = {r["id"] for r in bm.get("/api/v1/debtors/").json()["results"]}
    assert str(w["contracts"][0].pk) not in ids and str(w["contracts"][1].pk) in ids


def test_course_paths_report(api, make_user, world):
    """Bitiruvchilar yo'nalishi: boshqa kursda keyin boshlangan shartnoma = «o'tdi»; boshqa sabab bilan to'xtaganlar bitiruvchi emas."""
    w = world
    Group.objects.filter(pk=w["group"].pk).update(end_date=TODAY - datetime.timedelta(days=1))
    back = Course.objects.create(name="Backend")
    back.branches.set([w["branch"]])
    g2 = Group.objects.create(branch=w["branch"], course=back, day_pattern=w["pattern"], time=w["time"], teacher=w["teacher"], room=w["room"], start_date=TODAY, number=1)
    Contract.objects.create(branch=w["branch"], student=w["students"][0], course=back, group=g2, number=10, start_date=TODAY)
    Contract.objects.filter(pk=w["contracts"][1].pk).update(end_date=TODAY - datetime.timedelta(days=2), stop_reason="Moliyaviy qiyinchilik")
    bm = api(make_user("BOSH_MENEJER"))
    assert bm.get(f"/api/v1/reports/course-paths/?course={w['course'].pk}").json()["total"] == 0  # standart: #194 dan boshlab
    d = bm.get(f"/api/v1/reports/course-paths/?course={w['course'].pk}&from_group=1").json()
    assert d["total"] == 2 and d["moved"] == 1 and d["dropped"] == 1
    assert d["by_course"] == {"Backend": 1} and d["groups"][0]["graduates"] == 2
    moved = [r for r in d["rows"] if r["moved_course"]]
    assert len(moved) == 1 and moved[0]["student"].startswith("Talaba0")
    assert api(make_user("USTOZ")).get("/api/v1/reports/course-paths/").status_code == 403


# ------------------------------------------------------------------ yosh bo'yicha narx (2026-11-13)

def test_adult_price_by_lead_age_group(api, make_user, world):
    w = world
    src = LeadSource.objects.create(name="Instagram")
    adult, teen, unknown = w["students"]
    Lead.objects.create(branch=w["branch"], student=adult, source=src, course=w["course"], status="5", age_group="25-27")
    Lead.objects.create(branch=w["branch"], student=teen, source=src, course=w["course"], status="5", age_group="16-18")
    bm = api(make_user("BOSH_MENEJER"))
    r = bm.post("/api/v1/course-prices/", {"branch": str(w["branch"].pk), "course": str(w["course"].pk), "effective_from": f"{PREV:%Y-%m}", "price": 780000, "min_age": 25}, format="json")
    assert r.status_code == 201 and r.json()["min_age"] == 25
    take(api(w["teacher"]), w, [(c, "1", "") for c in w["contracts"]])
    debt = {c.student_id: Attendance.objects.get(contract=c).student_debt for c in w["contracts"]}
    assert debt[adult.pk] == Decimal(65000)    # 780 000 / 12
    assert debt[teen.pk] == Decimal(50000)     # 600 000 / 12
    assert debt[unknown.pk] == Decimal(50000)  # yosh guruhi noma'lum — oddiy narx
    # yosh guruhi tuzatilsa — qarz o'zi qayta hisoblanadi
    ld = Lead.objects.get(student=teen)
    ld.age_group = "28-30"
    ld.save()
    assert Attendance.objects.get(contract__student=teen).student_debt == Decimal(65000)
    # oddiy narxni o'zgartirish kattalar narxiga tegmaydi
    body = {"branch": str(w["branch"].pk), "course": str(w["course"].pk), "effective_from": f"{PREV:%Y-%m}", "price": 720000}
    assert bm.post("/api/v1/course-prices/", body, format="json").status_code == 200
    assert Attendance.objects.get(contract__student=adult).student_debt == Decimal(65000)
    assert Attendance.objects.get(contract__student=unknown).student_debt == Decimal(60000)
    assert CoursePrice.objects.filter(course=w["course"]).count() == 2


# ------------------------------------------------------------------ dars narxini aniq taqsimlash (2026-11-26)

@pytest.mark.parametrize("price", [500000, 650000, 600000, 499999])
@pytest.mark.parametrize("freq", [4, 7, 11, 12, 13, 14, 26])
def test_lesson_shares_sum_to_month_price(price, freq):
    shares = [calc.lesson_share(price, freq, n) for n in range(1, freq + 1)]
    assert sum(shares) == price
    assert max(shares) - min(shares) <= 1
    assert calc.lesson_share(price, freq, freq + 1) == shares[0]  # kalendarda ortiqcha dars — boshidan


def test_full_month_charges_exactly_the_price(world):
    """Sesh/Pay/Shan, 2026-noyabr: 12 dars × 500 000 ÷ 12 — yig'indi aniq 500 000 (avval 500 004 edi)."""
    w = world
    tts = DayPattern.objects.create(name="", weekdays=[2, 4, 6])
    month = datetime.date(2026, 11, 1)
    CoursePrice.objects.create(branch=w["branch"], course=w["course"], effective_from=month, price=500000)
    LessonFrequency.objects.filter(year=2026, month=11).delete()
    LessonFrequency.objects.create(branch=w["branch"], day_pattern=tts, year=2026, month=11, frequency=12, status="Tasdiqlangan").courses.set([w["course"]])
    days = [datetime.date(2026, 11, d) for d in (3, 5, 7, 10, 12, 14, 17, 19, 21, 24, 26, 28)]
    c = calc.Calculator()
    assert [c.lesson_no(tts.pk, d) for d in days] == list(range(1, 13))
    contract = w["contracts"][0]
    for d in days:  # eski usulda yozilgan qatorlar
        Attendance.objects.create(branch=w["branch"], group=w["group"], course=w["course"], contract=contract, day_pattern=tts, date=d, status="1",
                                  teacher=w["teacher"], student_debt=41667)
    calc.recalculate(Attendance.objects.filter(contract=contract))
    debts = list(Attendance.objects.filter(contract=contract).order_by("date").values_list("student_debt", flat=True))
    assert sum(debts) == 500000 and set(debts) == {Decimal(41666), Decimal(41667)}
