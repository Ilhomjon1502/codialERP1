"""Suhbatdan keyin AI taklifi (2026-12-18): yozuv → analysis (audio) → claims (matn, `note`) → taklif → administrator tahrirlab tasdiqlaydi.
Gemini bitta qo'ng'iroqqa ikki marta chaqiriladi (analysis + claims); taklif uchun alohida chaqiruv yo'q."""

import datetime

import pytest
from django.utils import timezone

from apps.ai_assistant import providers
from apps.calls import ai_notes, claims
from apps.calls.models import CallAnalysis, CallRecord, CallSuggestion
from apps.crm.models import Lead, LeadComment, Student
from apps.references.models import LeadSource
from tests.test_calls import device  # noqa: F401 — fixture
from tests.test_education import world  # noqa: F401 — fixture

pytestmark = pytest.mark.django_db
H = datetime.timedelta
S = CallSuggestion.State

TRANSCRIPT = ("[0:05] Xodim: Assalomu alaykum, Codial. [0:10] Mijoz: Frontend kursi narxi qancha? [0:30] Xodim: Oyiga 600 ming. "
              "[0:50] Mijoz: Dadam bilan maslahatlashib ko'ray, ertaga kechqurun qo'ng'iroq qilsangiz bo'ladi. [1:05] Xodim: Albatta, ertaga qo'ng'iroq qilaman. " * 2)
QUOTE = "ertaga kechqurun qo'ng'iroq qilsangiz bo'ladi"


@pytest.fixture(autouse=True)
def ai_on(monkeypatch, settings):
    settings.AI_CALL_NOTES = True
    settings.CALL_COACH = True
    monkeypatch.setattr(providers, "configured", lambda: True)
    monkeypatch.setattr(providers, "used_model", lambda: "test-model")
    monkeypatch.setattr(providers, "used_usage", lambda: {"in": 1, "out": 1})


def when(**delta):
    return (timezone.localtime() + H(**delta)).strftime("%Y-%m-%d %H:%M")


def note_raw(**kw):
    return {"talked": True, "summary": "Frontend narxini so'radi, ertaga javob beradi.", "status": "1", "callback_at": when(days=1), "quote": QUOTE, "t": 50, **kw}


def mk(world, device, status="2", transcript=TRANSCRIPT, lead=True, student=None, purpose=""):  # noqa: F811
    src, _ = LeadSource.objects.get_or_create(name="Instagram")
    student = student or Student.objects.create(branch=world["branch"], first_name="Zafarbek", last_name="Qodirov", phone1="900000000")  # shartnomasiz — haqiqiy lid
    ld = Lead.objects.create(branch=world["branch"], student=student, source=src, course=world["course"], status=status) if lead else None
    now = timezone.now()
    rec = CallRecord.objects.create(device=device, branch=world["branch"], external_id="1-1", direction="Chiquvchi", number="+998900000000", phone="900000000",
                                    started_at=now - H(minutes=12), duration=90, lead=ld, audio_duration=88, audio_size=5000, audio_at=now - H(minutes=10))
    an = CallAnalysis.objects.create(call=rec, status=CallAnalysis.State.DONE, transcript=transcript, rubric_version="1", model="analysis-model", purpose=purpose)
    return ld, rec, an


def run_claims(monkeypatch, an, raw, seen=None):
    def fake(system, user, strong=False, audio=None, attachment=None, timeout=None, model=None):
        if seen is not None:
            seen.append({"system": system, "user": user, "audio": audio})
        return raw

    monkeypatch.setattr(providers, "complete_json", fake)
    claims.extract(CallAnalysis.objects.select_related("call__lead__course").get(pk=an.pk))
    an.refresh_from_db()


# ------------------------------------------------------------------ claims: bitta matn chaqiruvida note ham

def test_claims_call_also_returns_note_for_lead_calls(world, device, monkeypatch):  # noqa: F811
    ld, rec, an = mk(world, device)
    seen = []
    run_claims(monkeypatch, an, {"claims": [], "note": note_raw()}, seen)
    note = an.result["claims"]["note"]
    assert note["talked"] and note["status"] == "1" and note["callback_at"] and "narx" in note["summary"] and note["why"] == QUOTE
    assert len(seen) == 1 and seen[0]["audio"] is None  # audio qayta yuborilmaydi
    assert "LIDga" in seen[0]["system"] and "Lid hozirgi holati: 2" in seen[0]["user"]
    # Gemini'ga ism va telefon bormaydi
    assert "Zafarbek" not in seen[0]["user"] and "Qodirov" not in seen[0]["user"] and "900000000" not in seen[0]["user"]


def test_claims_call_without_lead_has_no_note(world, device, monkeypatch):  # noqa: F811
    _, rec, an = mk(world, device, lead=False)
    seen = []
    run_claims(monkeypatch, an, {"claims": []}, seen)
    assert "note" not in an.result["claims"] and "LIDga" not in seen[0]["system"]


def test_unverified_quote_drops_status_and_time_but_keeps_summary(world, device, monkeypatch):  # noqa: F811
    _, _, an = mk(world, device)
    run_claims(monkeypatch, an, {"claims": [], "note": note_raw(quote="bu gap suhbatda umuman aytilmagan")})
    note = an.result["claims"]["note"]
    assert note["talked"] and note["summary"] and note["status"] == "" and note["callback_at"] == "" and note["why"] == ""


def test_same_status_and_bad_values_are_dropped(world, device, monkeypatch):  # noqa: F811
    _, _, an = mk(world, device, status="1")
    run_claims(monkeypatch, an, {"claims": [], "note": note_raw(status="1", callback_at="ertaga")})
    note = an.result["claims"]["note"]
    assert note["status"] == "" and note["callback_at"] == ""
    run_claims(monkeypatch, an, {"claims": [], "note": note_raw(status="5")})  # 5 — Gemini tanlay olmaydi
    assert an.result["claims"]["note"]["status"] == ""


def test_old_analysis_without_note_is_reextracted_once(world, device, monkeypatch):  # noqa: F811
    _, _, an = mk(world, device)
    an.result = {"claims": {"v": "1", "attempts": 1, "items": [], "done": True, "at": (timezone.now() - H(hours=1)).isoformat()}}
    an.save()
    assert [a.pk for a in claims.pending()] == [an.pk]
    run_claims(monkeypatch, an, {"claims": [], "note": note_raw()})
    assert claims.pending() == []


def test_short_transcript_marks_note_empty_so_queue_does_not_clog(world, device, monkeypatch):  # noqa: F811
    _, _, an = mk(world, device, transcript="[0:01] Xodim: Alo.")
    monkeypatch.setattr(providers, "complete_json", lambda *a, **k: pytest.fail("Gemini chaqirilmasligi kerak"))
    claims.run()
    an.refresh_from_db()
    assert an.result["claims"]["note"] == {"talked": False} and claims.pending() == []


# ------------------------------------------------------------------ tick: note → taklif (Gemini'siz)

def test_tick_makes_suggestion_without_touching_lead(world, device, monkeypatch):  # noqa: F811
    lead, rec, an = mk(world, device)
    run_claims(monkeypatch, an, {"claims": [], "note": note_raw()})
    monkeypatch.setattr(providers, "complete_json", lambda *a, **k: pytest.fail("taklif uchun Gemini chaqirilmaydi"))
    assert ai_notes.tick() == 1
    s = rec.suggestion
    assert s.state == S.PENDING and s.status == "1" and s.callback_at and "narx" in s.comment and s.model == "analysis-model" and s.note == QUOTE
    lead.refresh_from_db()
    assert lead.status == "2" and lead.callback_at is None and not LeadComment.objects.filter(lead=lead).exists()
    assert ai_notes.tick() == 0  # ikkinchi marta yaratilmaydi


def test_tick_waits_for_claims_and_skips_non_lead_calls(world, device, monkeypatch):  # noqa: F811
    _, rec, an = mk(world, device)
    assert ai_notes.tick() == 0  # va'dalar hali ajratilmagan
    an.result = {"claims": {"done": True, "items": []}}  # eski tahlil: «note» yo'q — claims.pending qayta ajratadi
    an.save()
    assert ai_notes.tick() == 0 and not CallSuggestion.objects.exists()
    CallRecord.objects.all().delete()
    _, _, an2 = mk(world, device, lead=False)
    an2.result = {"claims": {"done": True, "items": []}}
    an2.save()
    assert ai_notes.tick() == 0


def test_not_talked_is_skipped_and_past_callback_dropped(world, device, monkeypatch):  # noqa: F811
    _, rec, an = mk(world, device)
    run_claims(monkeypatch, an, {"claims": [], "note": {"talked": False}})
    ai_notes.tick()
    assert rec.suggestion.state == S.SKIPPED
    CallSuggestion.objects.all().delete()
    run_claims(monkeypatch, an, {"claims": [], "note": note_raw(callback_at=when(days=-1), status="")})
    ai_notes.tick()
    s = CallSuggestion.objects.get(call=rec)
    assert s.state == S.PENDING and s.callback_at is None and s.comment


def test_expired_suggestion_leaves_list(world, device, monkeypatch):  # noqa: F811
    _, rec, an = mk(world, device)
    run_claims(monkeypatch, an, {"claims": [], "note": note_raw()})
    ai_notes.tick()
    CallSuggestion.objects.update(created_at=timezone.now() - H(days=4))
    ai_notes.tick()
    rec.suggestion.refresh_from_db()
    assert rec.suggestion.state == S.SKIPPED and rec.suggestion.error == "Eskirdi"


def test_off_switch(world, device, monkeypatch, settings):  # noqa: F811
    _, _, an = mk(world, device)
    run_claims(monkeypatch, an, {"claims": [], "note": note_raw()})
    settings.AI_CALL_NOTES = False
    assert ai_notes.tick() == 0 and not CallSuggestion.objects.exists()


def suggest(world, device, monkeypatch, **kw):  # noqa: F811
    lead, rec, an = mk(world, device, **kw)
    run_claims(monkeypatch, an, {"claims": [], "note": note_raw()})
    ai_notes.tick()
    return lead, rec


# ------------------------------------------------------------------ API

def test_list_edit_and_apply(api, make_user, world, device, monkeypatch):  # noqa: F811
    lead, rec = suggest(world, device, monkeypatch)
    ah = make_user("ADMINISTRATOR_HISOBCHI")
    c = api(ah)
    items = c.get("/api/v1/call-suggestions/").json()
    assert len(items) == 1 and items[0]["lead"]["course"] == "Frontend" and items[0]["has_audio"] is False and items[0]["status"] == "1"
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
    lead, _ = suggest(world, device, monkeypatch)
    c = api(make_user("ADMINISTRATOR_HISOBCHI"))
    sid = c.get("/api/v1/call-suggestions/").json()[0]["id"]
    assert c.post(f"/api/v1/call-suggestions/{sid}/apply/", {"comment": ""}, format="json").status_code == 400
    r = c.post(f"/api/v1/call-suggestions/{sid}/apply/", {"comment": "ok", "status": "1"}, format="json")  # 1-holatda vaqt majburiy
    assert r.status_code == 400 and "callback_at" in r.json()
    assert CallSuggestion.objects.get().state == S.PENDING  # xatoda taklif ochiq qoladi
    lead.refresh_from_db()
    assert lead.status == "2"


def test_dismiss(api, make_user, world, device, monkeypatch):  # noqa: F811
    lead, _ = suggest(world, device, monkeypatch)
    c = api(make_user("ADMINISTRATOR_HISOBCHI"))
    sid = c.get("/api/v1/call-suggestions/").json()[0]["id"]
    assert c.post(f"/api/v1/call-suggestions/{sid}/dismiss/").status_code == 200
    assert CallSuggestion.objects.get().state == S.DISMISSED and c.get("/api/v1/call-suggestions/").json() == []
    lead.refresh_from_db()
    assert lead.status == "2"


def test_teacher_cannot_see_or_apply(api, make_user, world, device, monkeypatch):  # noqa: F811
    suggest(world, device, monkeypatch)
    t = api(world["teacher"])
    assert t.get("/api/v1/call-suggestions/").json() == []
    sid = CallSuggestion.objects.get().pk
    assert t.post(f"/api/v1/call-suggestions/{sid}/apply/", {"comment": "x"}, format="json").status_code in (403, 404)
    assert CallSuggestion.objects.get().state == S.PENDING


# ------------------------------------------------------------------ o'qiyotgan talaba / savdoga aloqasi yo'q suhbat — taklif chiqmaydi

def test_studying_student_gets_no_note_or_suggestion(world, device, monkeypatch):  # noqa: F811
    # lidi 5-holatda (o'qishni boshlagan) — «Keyinroq o'qiydi» taklif qilinmasin
    _, rec, an = mk(world, device, status="5")
    seen = []
    run_claims(monkeypatch, an, {"claims": [], "note": note_raw()}, seen)
    assert "note" not in an.result["claims"] and "LIDga" not in seen[0]["system"] and ai_notes.tick() == 0
    assert not CallSuggestion.objects.exists()


def test_student_with_contract_gets_no_note(world, device, monkeypatch):  # noqa: F811
    _, _, an = mk(world, device, student=world["students"][0])  # shartnomasi bor
    seen = []
    run_claims(monkeypatch, an, {"claims": [], "note": note_raw()}, seen)
    assert "note" not in an.result["claims"] and ai_notes.tick() == 0 and claims.pending() == []


def test_existing_student_call_purpose_gets_no_note(world, device, monkeypatch):  # noqa: F811
    _, _, an = mk(world, device, purpose="existing_student")
    run_claims(monkeypatch, an, {"claims": [], "note": note_raw()})
    assert "note" not in an.result["claims"] and ai_notes.tick() == 0


def test_pending_suggestion_is_withdrawn_when_lead_started_studying(world, device, monkeypatch):  # noqa: F811
    lead, rec = suggest(world, device, monkeypatch)
    assert CallSuggestion.objects.get().state == S.PENDING
    Lead.objects.filter(pk=lead.pk).update(status="5")  # o'qishni boshladi
    ai_notes.tick()
    s = CallSuggestion.objects.get()
    assert s.state == S.SKIPPED and "o'qiyapti" in s.error
