"""Asoschiga qo'ng'iroqlar bo'yicha kunlik BITTA xulosa (2026-12-26): har bir yozuv va izoh unga bormaydi, Bosh menejerga avvalgidek boradi."""

import datetime

import pytest
from django.utils import timezone

from apps.calls import coach
from apps.calls.models import CallAnalysis, CallRecord
from apps.notifications.models import TelegramLink
from tests.test_calls import device  # noqa: F401 — fixture
from tests.test_education import world  # noqa: F401 — fixture

pytestmark = pytest.mark.django_db
H = datetime.timedelta
DAY = datetime.date(2026, 12, 25)
NOW = timezone.make_aware(datetime.datetime(2026, 12, 25, 19, 5))


def crit(label, score, top, status="partial"):
    return {"key": label, "label": label, "status": status, "score": score, "max": top, "evidence": [], "reason": ""}


def mk(world, device, n, score=60, sales=True, agreed=True, days_ago=0, agent=None, **result):  # noqa: F811
    c = CallRecord.objects.create(device=device, branch=world["branch"], external_id=f"{n}-1", direction="Chiquvchi", number=f"+99890000000{n}", phone=f"90000000{n}",
                                  started_at=NOW - H(hours=n, days=days_ago), duration=90, audio="call_audio/x.ogg", audio_duration=88, audio_size=5000,
                                  audio_at=NOW - H(hours=1), agent=agent, contact_name="Sirli Mijoz")
    res = {"criteria": [crit("Muloqotni boshlash", 9, 10), crit("Ehtiyojni aniqlash", 6, 20)] if sales else [], "red_flags": [], "objections": [],
           "next_step": {"agreed": agreed, "description": ""}, **result}
    return CallAnalysis.objects.create(call=c, status=CallAnalysis.State.DONE, rubric_version="1", model="m", purpose="sales_new" if sales else "other", is_sales=sales,
                                       score=score if sales else None, coverage="full", finished_at=NOW - H(minutes=30), result=res)


@pytest.fixture
def people(make_user):
    TelegramLink.objects.create(user=make_user("BOSH_MENEJER"), chat_id=11)
    TelegramLink.objects.create(user=make_user("ASOSCHI"), chat_id=22)


def run():
    audio, text = [], []
    n, _ = coach.digest(day=DAY, now=NOW, send_audio=lambda c, chat, cap: audio.append(chat) or {"message_id": 5},
                        send_text=lambda chat, t, reply_to=None, markup=None: text.append((chat, t)))
    return n, audio, text


def test_founder_gets_one_text_without_audio_manager_gets_everything(world, device, people):  # noqa: F811
    for n in (1, 2, 3):
        mk(world, device, n)
    n, audio, text = run()
    assert n == 3
    assert audio == [11, 11, 11]                          # audio faqat Bosh menejerga
    mine = [t for chat, t in text if chat == 22]
    assert len(mine) == 1 and mine[0].startswith("📞 <b>Qo'ng'iroqlar xulosasi — 25.12.2026</b>")
    assert "Sirli Mijoz" not in mine[0] and "900000" not in mine[0]  # mijoz ismi va raqami yo'q
    assert len([1 for chat, _ in text if chat == 11]) == 4  # xulosa + 3 ta izoh
    assert run() == (0, [], [])                           # ikkinchi marta yuborilmaydi


def test_founder_text_content(world, device, make_user):  # noqa: F811
    robiya = make_user("ADMINISTRATOR", full_name="Robiya Test")
    rows = [mk(world, device, 1, score=80, agent=robiya, objections=[{"label": "price", "quote": "", "handled": "missing"}]),
            mk(world, device, 2, score=40, agent=robiya, agreed=False, red_flags=[{"label": "bosim", "quote": "", "t": 1}],
               objections=[{"label": "price", "quote": "", "handled": "missing"}, {"label": "think", "quote": "", "handled": "partial"}],
               claims={"items": [{"kind": "callback", "verdict": "missing"}, {"kind": "callback", "verdict": "ok"}]}),
            mk(world, device, 3, score=None, sales=False, days_ago=1)]
    t = coach.founder_text(DAY, rows)
    assert "Bugun 2 ta suhbat bo'ldi. Tahlil qilindi: 3 ta (shundan 1 tasi oldingi kunlardan), sotuv suhbati — 2 ta." in t
    assert "Keyingi qadam kelishildi: 1/2" in t and "Robiya Test: 2 ta sotuv suhbati, o'rtacha 60/100" in t
    assert "Kuchli tomon: Muloqotni boshlash (90%)" in t and "Zaif tomon: Ehtiyojni aniqlash (30%)" in t
    assert "narx qimmat (2), o'ylab ko'raman (1)" in t
    assert "suhbatlar o'rtacha o'tdi (o'rtacha 60/100)" in t
    assert "1 ta va'da tizimga yozilmagan" in t and "1 ta suhbatni tinglab tekshirish kerak" in t


def test_founder_text_without_sales_calls(world, device):  # noqa: F811
    t = coach.founder_text(DAY, [mk(world, device, 1, sales=False)])
    assert "bugun sotuv suhbati bo'lmadi" in t and "Xodimlar" not in t and "Kuchli tomon" not in t


def test_manager_failure_does_not_block_founder(world, device, people):  # noqa: F811
    mk(world, device, 1)
    got = []

    def send_text(chat, t, reply_to=None, markup=None):
        if chat == 11:
            raise RuntimeError("telegram")
        got.append(chat)

    assert coach.digest(day=DAY, now=NOW, send_audio=lambda *a: {}, send_text=send_text)[0] == 1
    assert got == [22]


def test_single_recordings_are_not_sent_to_founder_by_default(settings):
    assert settings.IG_CALLS_AUDIO is False
