"""«Boshqa» to'xtatish sababi: izohsiz saqlanmaydi, boshqa sababga o'tilsa izoh tozalanadi."""

import pytest

from apps.education.models import Contract

from .test_education import TODAY, world  # noqa: F401

pytestmark = pytest.mark.django_db


def test_other_reason_requires_note(api, make_user, world):  # noqa: F811
    c = world["contracts"][0]
    adm = api(make_user("ADMINISTRATOR_HISOBCHI"))
    url = f"/api/v1/contracts/{c.pk}/"
    body = {"end": TODAY.isoformat(), "stop_reason": "Boshqa"}
    for note in ({}, {"stop_note": "   "}):
        r = adm.patch(url, {**body, **note, "comment": "eski izoh"}, format="json")
        assert r.status_code == 400 and "stop_note" in r.json()
    r = adm.patch(url, {**body, "stop_note": " Boshqa shaharga ko'chdi "}, format="json")
    assert r.status_code == 200, r.content
    assert r.json()["stop_note"] == "Boshqa shaharga ko'chdi"
    assert Contract.objects.get(pk=c.pk).stop_text == "Boshqa: Boshqa shaharga ko'chdi"
    assert adm.patch(url, {"stop_reason": "Moliyaviy qiyinchilik"}, format="json").json()["stop_note"] == ""
