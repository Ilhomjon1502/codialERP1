"""Kunlik reja botda: 8:00 so'rov → reja → topshiriqlar; 18:30 so'rov → hisobot → bajarildi/bajarilmadi; natija Bosh menejerga."""

import datetime

import pytest
from django.utils import timezone

from apps.ai_assistant import providers
from apps.core.roles import RoleCode as R
from apps.notifications import services as notif
from apps.notifications.models import Outbox, TelegramLink
from apps.tasks import daily
from apps.tasks.models import DailyPlan, DailyPlanMember, StaffTask

pytestmark = pytest.mark.django_db
S = StaffTask.Status
DAY = datetime.date(2026, 12, 16)


def at(h, m, day=DAY):
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(h, m)))


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr("django.db.transaction.on_commit", lambda f, *a, **k: f())
    monkeypatch.setattr(providers, "configured", lambda: False)
    sent = []
    monkeypatch.setattr(notif, "api", lambda method, **kw: sent.append((method, kw)) or {})
    return sent


@pytest.fixture
def people(make_user):
    worker, bm = make_user(R.MARKETOLOG), make_user(R.BOSH_MENEJER)
    TelegramLink.objects.create(user=worker, chat_id=100)
    TelegramLink.objects.create(user=bm, chat_id=200)
    DailyPlanMember.objects.create(user=worker)
    return worker, bm


def msg(text, chat=100):
    return {"chat": {"id": chat}, "text": text}


def to(chat):
    return list(Outbox.objects.filter(chat_id=chat).order_by("id").values_list("text", flat=True))


def test_nothing_before_time(people):
    daily.tick(at(7, 59))
    daily.tick(at(12, 0))
    daily.tick(at(18, 29))
    assert not Outbox.objects.exists()


def test_sunday_silent(people):
    sunday = datetime.date(2026, 12, 20)
    daily.tick(at(8, 0, sunday))
    daily.tick(at(18, 30, sunday))
    assert not Outbox.objects.exists() and not DailyPlan.objects.exists()


def test_morning_asks_once(people):
    daily.tick(at(8, 0))
    daily.tick(at(8, 1))
    assert len(to(100)) == 1 and "Bugun qiladigan ishlaringizni" in to(100)[0]


def test_full_day(people):
    worker, _ = people
    daily.tick(at(8, 0))
    assert daily.handle_update(msg("1. Reels montaj\n2. Target sozlash\n3. Banner chiqarish"), now=at(8, 30))
    tasks = list(StaffTask.objects.order_by("created_at"))
    assert [t.title for t in tasks] == ["Reels montaj", "Target sozlash", "Banner chiqarish"]
    assert all(t.source == "bot" and t.status == S.OPEN and t.assignee == worker and not t.remind_assignee for t in tasks)
    assert any("bugungi reja" in t and "Target sozlash" in t for t in to(200))

    daily.tick(at(18, 30))
    daily.tick(at(18, 31))
    ask = [t for t in to(100) if "nimalar qildingiz" in t]
    assert len(ask) == 1 and "1. Reels montaj" in ask[0]

    assert daily.handle_update(msg("1. bajarildi, 2 ta video\n2. bajarilmadi, kabinet bloklangan"), now=at(19, 0))
    got = {t.title: t.status for t in StaffTask.objects.all()}
    assert got == {"Reels montaj": S.DONE, "Target sozlash": S.FAILED, "Banner chiqarish": S.FAILED}
    assert DailyPlan.objects.get().state == "done"
    assert any("kun yakuni" in t and "1/3" in t for t in to(200))
    # hisobotdan keyingi xabar kunlik rejaga kirmaydi
    assert not daily.handle_update(msg("yana bir gap"), now=at(19, 5))


def test_report_without_plan(people):
    daily.tick(at(18, 30))
    assert "Qilgan ishlaringizni" in to(100)[0]
    assert daily.handle_update(msg("1. 3 ta post qo'ydim\n2. Video ulgurmadim"), now=at(18, 40))
    assert sorted(StaffTask.objects.values_list("status", flat=True)) == sorted([S.DONE, S.FAILED])


def test_ai_result_is_used(people, monkeypatch):
    daily.tick(at(8, 0))
    daily.handle_update(msg("1. Post\n2. Video"), now=at(8, 10))
    daily.tick(at(18, 30))
    monkeypatch.setattr(providers, "configured", lambda: True)
    monkeypatch.setattr(providers, "complete_json", lambda *a, **k: {
        "transcript": "post qildim, videoga vaqt qolmadi, yana banner qildim",
        "results": [{"n": 1, "done": True, "comment": "chiqdi"}, {"n": 2, "done": False, "comment": "vaqt qolmadi"}],
        "extra": [{"title": "Banner", "done": True}]})
    daily.handle_update(msg("post qildim, videoga vaqt qolmadi, yana banner qildim"), now=at(19, 0))
    got = {t.title: (t.status, t.done_comment) for t in StaffTask.objects.all()}
    assert got == {"Post": (S.DONE, "chiqdi"), "Video": (S.FAILED, "vaqt qolmadi"), "Banner": (S.DONE, "")}


def test_no_answer_reported_next_morning(people):
    daily.tick(at(18, 30))
    daily.tick(at(8, 0, DAY + datetime.timedelta(days=1)))
    assert any("javob bermadi" in t for t in to(200))


def test_other_users_not_intercepted(people):
    daily.tick(at(8, 0))
    assert not daily.handle_update(msg("1. salom", chat=200), now=at(8, 30))
    assert not daily.handle_update(msg("/start ABC"), now=at(8, 30))


def test_api_category(people, api):
    worker, bm = people
    daily.tick(at(8, 0))
    daily.handle_update(msg("1. Reels"), now=at(8, 30))
    for u in (worker, bm):
        c = api(u)
        r = c.get("/api/v1/tasks/?box=all&source=bot")
        assert r.status_code == 200 and [t["source"] for t in r.json()] == ["bot"]
