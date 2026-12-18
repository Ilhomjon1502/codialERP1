"""Suhbatdan keyin AI taklifi (2026-12-18): yozuv → Gemini → taklif → administrator tahrirlab tasdiqlaydi."""

import datetime

import pytest
from django.core.files.base import ContentFile
from django.utils import timezone

from apps.ai_assistant import providers
from apps.calls import ai_notes
from apps.calls.models import CallRecord, CallSuggestion
from apps.crm.models import Lead, LeadComment
from apps.references.models import LeadSource
from tests.test_calls import device  # noqa: F401 — fixture
from tests.test_education import world  # noqa: F401 — fixture

pytestmark = pytest.mark.django_db
H = datetime.timedelta
S = CallSuggestion.State


@pytest.fixture(autouse=True)
def ai_on(monkeypatch, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    settings.AI_CALL_NOTES = True
    monkeypatch.setattr(providers, "configured", lambda: True)
    monkeypatch.setattr(providers, "used_model", lambda: "test-model")
    return None


def fake_ai(monkeypatch, out, seen=None):
    def run(system, user, strong=False, audio=None, attachment=None, timeout=None):
        if seen is not None:
            seen.append({"system": system, "audio": audio})
        if isinstance(out, Exception):
            raise out
        return out

    monkeypatch.setattr(providers, "complete_json", run)


def mk(world, device, status="2", minutes_ago=10, duration=90, audio_duration=88, **kw):  # noqa: F811
    src, _ = LeadSource.objects.get_or_create(name="Instagram")
    lead = Lead.objects.create(branch=world["branch"], student=world["students"][0], source=src, course=world["course"], status=status)
    now = timezone.now()
    rec = CallRecord.objects.create(device=device, branch=world["branch"], external_id=f"{minutes_ago}-1", direction="Chiquvchi", number="+998900000000",
                                    phone="900000000", started_at=now - H(minutes=minutes_ago + 2), duration=duration, lead=lead, audio_duration=audio_duration,
                                    audio_size=5000, audio_at=now - H(minutes=minutes_ago), **kw)
    rec.audio.save("x.ogg", ContentFile(b"OggS" + b"0" * 5000), save=True)
    return lead, rec


def when(**delta):
    return (timezone.localtime() + H(**delta)).strftime("%Y-%m-%d %H:%M")


GOOD = lambda: {"talked": True, "summary": "Frontend narxini so'radi, ertaga javob beradi.", "status": "1", "callback_at": when(days=1), "why": "«ertaga qo'ng'iroq qiling»"}  # noqa: E731


def test_tick_makes_suggestion_without_touching_lead(world, device, monkeypatch):  # noqa: F811
    lead, rec = mk(world, device)
    seen = []
    fake_ai(monkeypatch, GOOD(), seen)
    assert ai_notes.tick() == 1
    s = rec.suggestion
    assert s.state == S.PENDING and s.status == "1" and s.callback_at and "narx" in s.comment and s.model == "test-model"
    lead.refresh_from_db()
    assert lead.status == "2" and lead.callback_at is None and not LeadComment.objects.filter(lead=lead).exists()
    # Gemini'ga ism va telefon bormaydi, ovoz boradi
    system = seen[0]["system"]
    assert world["students"][0].first_name not in system and "900000000" not in system and seen[0]["audio"][1] == "audio/ogg"
    assert ai_notes.tick() == 0  # qayta tahlil qilinmaydi


def test_not_talked_or_empty_is_skipped(world, device, monkeypatch):  # noqa: F811
    _, rec = mk(world, device)
    fake_ai(monkeypatch, {"talked": False})
    ai_notes.tick()
    assert rec.suggestion.state == S.SKIPPED


def test_past_callback_and_same_status_are_dropped(world, device, monkeypatch):  # noqa: F811
    _, rec = mk(world, device, status="1")
    fake_ai(monkeypatch, {"talked": True, "summary": "Gaplashdik.", "status": "1", "callback_at": when(days=-1), "why": ""})
    ai_notes.tick()
    s = rec.suggestion
    assert s.status == "" and s.callback_at is None and s.comment == "Gaplashdik."


def test_conditions_for_analysis(world, device, monkeypatch):  # noqa: F811
    calls = []
    fake_ai(monkeypatch, GOOD(), calls)
    mk(world, device, minutes_ago=0)  # yozuv hozirgina yuklangan — biroz kutamiz
    assert ai_notes.tick() == 0
    CallRecord.objects.all().delete()
    Lead.objects.all().delete()
    mk(world, device, duration=10, audio_duration=10)  # juda qisqa
    assert ai_notes.tick() == 0
    CallRecord.objects.all().delete()
    Lead.objects.all().delete()
    mk(world, device, duration=300, audio_duration=60)  # yozuv suhbatdan ancha qisqa: to'liq fayl kutiladi
    assert ai_notes.tick() == 0 and not calls
    CallRecord.objects.update(started_at=timezone.now() - H(hours=2), audio_at=timezone.now() - H(minutes=40))  # 30 daqiqa o'tdi — borini tahlil qilamiz
    assert ai_notes.tick() == 1


def test_gemini_error_is_retried_then_given_up(world, device, monkeypatch):  # noqa: F811
    _, rec = mk(world, device)
    fake_ai(monkeypatch, providers.ProviderError("xato"))
    ai_notes.tick()
    assert rec.suggestion.state == S.ERROR and rec.suggestion.tries == 1
    assert ai_notes.tick() == 0  # 5 daqiqa kutiladi
    now = timezone.now()
    for _ in (1, 2):
        CallSuggestion.objects.update(updated_at=now - H(minutes=10))
        ai_notes.tick(now)
    rec.suggestion.refresh_from_db()
    assert rec.suggestion.state == S.SKIPPED and rec.suggestion.tries == 3


def test_expired_suggestion_leaves_list(world, device, monkeypatch):  # noqa: F811
    _, rec = mk(world, device)
    fake_ai(monkeypatch, GOOD())
    ai_notes.tick()
    CallSuggestion.objects.update(created_at=timezone.now() - H(days=4))
    ai_notes.tick()
    rec.suggestion.refresh_from_db()
    assert rec.suggestion.state == S.SKIPPED and rec.suggestion.error == "Eskirdi"


def test_off_switch(world, device, monkeypatch, settings):  # noqa: F811
    mk(world, device)
    fake_ai(monkeypatch, GOOD())
    settings.AI_CALL_NOTES = False
    assert ai_notes.tick() == 0 and not CallSuggestion.objects.exists()


# ------------------------------------------------------------------ API

def test_list_edit_and_apply(api, make_user, world, device, monkeypatch):  # noqa: F811
    lead, rec = mk(world, device)
    fake_ai(monkeypatch, GOOD())
    ai_notes.tick()
    ah = make_user("ADMINISTRATOR_HISOBCHI")
    c = api(ah)
    items = c.get("/api/v1/call-suggestions/").json()
    assert len(items) == 1 and items[0]["lead"]["course"] == "Frontend" and items[0]["has_audio"] and items[0]["status"] == "1"
    sid = items[0]["id"]
    new_time = timezone.localtime() + H(days=2)
    r = c.post(f"/api/v1/call-suggestions/{sid}/apply/", {"comment": "Dadasi bilan maslahatlashadi", "status": "1", "callback_at": new_time.isoformat()}, format="json")
    assert r.status_code == 200, r.content
    lead.refresh_from_db()
    assert lead.status == "1" and abs((lead.callback_at - new_time).total_seconds()) < 60
    assert LeadComment.objects.get(lead=lead).comment == "📞 Dadasi bilan maslahatlashadi"
    s = CallSuggestion.objects.get()
    assert s.state == S.APPLIED and s.decided_by == ah and s.applied_comment == "Dadasi bilan maslahatlashadi"
    assert c.get("/api/v1/call-suggestions/").json() == []
    assert c.post(f"/api/v1/call-suggestions/{sid}/apply/", {"comment": "yana"}, format="json").status_code == 400  # ikki marta emas
    st = c.get("/api/v1/call-suggestions/stats/").json()
    assert st["applied"] == 1 and st["applied_unchanged"] == 0


def test_apply_requires_comment_and_time_for_callback_status(api, make_user, world, device, monkeypatch):  # noqa: F811
    lead, _ = mk(world, device)
    fake_ai(monkeypatch, GOOD())
    ai_notes.tick()
    c = api(make_user("ADMINISTRATOR_HISOBCHI"))
    sid = c.get("/api/v1/call-suggestions/").json()[0]["id"]
    assert c.post(f"/api/v1/call-suggestions/{sid}/apply/", {"comment": ""}, format="json").status_code == 400
    r = c.post(f"/api/v1/call-suggestions/{sid}/apply/", {"comment": "ok", "status": "1"}, format="json")  # 1-holatda vaqt majburiy
    assert r.status_code == 400 and "callback_at" in r.json()
    assert CallSuggestion.objects.get().state == S.PENDING  # xatoda taklif ochiq qoladi
    lead.refresh_from_db()
    assert lead.status == "2"


def test_dismiss(api, make_user, world, device, monkeypatch):  # noqa: F811
    lead, _ = mk(world, device)
    fake_ai(monkeypatch, GOOD())
    ai_notes.tick()
    c = api(make_user("ADMINISTRATOR_HISOBCHI"))
    sid = c.get("/api/v1/call-suggestions/").json()[0]["id"]
    assert c.post(f"/api/v1/call-suggestions/{sid}/dismiss/").status_code == 200
    assert CallSuggestion.objects.get().state == S.DISMISSED and c.get("/api/v1/call-suggestions/").json() == []
    lead.refresh_from_db()
    assert lead.status == "2"


def test_teacher_cannot_see_or_apply(api, make_user, world, device, monkeypatch):  # noqa: F811
    mk(world, device)
    fake_ai(monkeypatch, GOOD())
    ai_notes.tick()
    t = api(world["teacher"])
    assert t.get("/api/v1/call-suggestions/").json() == []
    sid = CallSuggestion.objects.get().pk
    assert t.post(f"/api/v1/call-suggestions/{sid}/apply/", {"comment": "x"}, format="json").status_code in (403, 404)
    assert CallSuggestion.objects.get().state == S.PENDING
