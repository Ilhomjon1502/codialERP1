"""To'lovni o'chirish so'rovi: xodim so'raydi, Bosh menejer tasdiqlaydi yoki rad etadi."""

import datetime

import pytest

from apps.finance.models import Payment, PaymentDeleteRequest
from apps.notifications.models import Outbox, TelegramLink

from .test_finance import TODAY, bal, fin, pay  # noqa: F401

pytestmark = pytest.mark.django_db


def ask(client, pid, reason="Boshqa shartnomaga kiritilgan"):
    return client.post(f"/api/v1/payments/{pid}/request_delete/", {"reason": reason}, format="json")


def test_request_approve_flow(api, fin, django_capture_on_commit_callbacks):  # noqa: F811
    for n, u in enumerate((fin["cashier"], fin["boss"]), start=1):
        TelegramLink.objects.create(user=u, chat_id=n)
    c, bm = api(fin["cashier"]), api(fin["boss"])
    pid = pay(c, fin, cash_type="CARD", cashbox=None).json()["id"]
    bm.post(f"/api/v1/payments/{pid}/approve_noncash/")
    Payment.objects.filter(pk=pid).update(date=TODAY - datetime.timedelta(days=10))  # eski va tasdiqlangan to'lov ham so'raladi
    assert c.delete(f"/api/v1/payments/{pid}/").status_code == 403
    assert ask(c, pid, "").status_code == 400
    with django_capture_on_commit_callbacks(execute=True):
        assert ask(c, pid).status_code == 201
    assert ask(c, pid).status_code == 400  # ikkinchi marta yuborilmaydi
    assert Outbox.objects.filter(chat_id=2, text__contains="o'chirish so'ralmoqda").count() == 1
    assert c.get("/api/v1/payments/").json()["results"][0]["delete_pending"] is True
    assert bm.get("/api/v1/approvals/").json()["deletes"] == 1
    assert c.get("/api/v1/approvals/").json()["deletes"] == 0

    req = bm.get("/api/v1/payment-deletes/?status=Kutilmoqda").json()[0]
    assert req["amount"] == 300000 and req["reason"]
    assert c.post(f"/api/v1/payment-deletes/{req['id']}/approve/").status_code == 403
    with django_capture_on_commit_callbacks(execute=True):
        assert bm.post(f"/api/v1/payment-deletes/{req['id']}/approve/").json()["status"] == "Tasdiqlandi"
    assert Payment.objects.filter(pk=pid).count() == 0 and bal(fin["card"]) == 0
    assert Outbox.objects.filter(chat_id=1, text__contains="To'lov o'chirildi").count() == 1
    assert bm.post(f"/api/v1/payment-deletes/{req['id']}/approve/").status_code == 400


def test_reject_and_direct_delete_closes_request(api, fin):  # noqa: F811
    c, bm = api(fin["cashier"]), api(fin["boss"])
    pid = pay(c, fin).json()["id"]
    ask(c, pid)
    rid = PaymentDeleteRequest.objects.get().pk
    assert bm.post(f"/api/v1/payment-deletes/{rid}/reject/", {}, format="json").status_code == 400
    assert bm.post(f"/api/v1/payment-deletes/{rid}/reject/", {"reason": "To'g'ri kiritilgan"}, format="json").json()["status"] == "Rad etildi"
    assert Payment.objects.filter(pk=pid).exists() and c.get("/api/v1/payments/").json()["results"][0]["delete_pending"] is False
    assert ask(c, pid).status_code == 201  # rad etilgach qayta so'rash mumkin
    assert bm.delete(f"/api/v1/payments/{pid}/").status_code == 204  # to'g'ridan-to'g'ri o'chirish so'rovni ham yopadi
    assert not PaymentDeleteRequest.objects.filter(status="Kutilmoqda").exists()
