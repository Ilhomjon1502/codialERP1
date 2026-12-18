"""Telefon operatori — kim hozir qabul telefonida gaplashayotgani (buyurtmachi qarori 2026-12-17).

Qo'ng'iroq ekranida operator ismi ko'rinadi («Oyjamol»). Noto'g'ri bo'lsa — qiz telefondan turib o'zini tanlaydi yoki ERP'da kirib/tugmani bosadi.
Qo'ng'iroq jurnalga tushganda `CallRecord.agent` qo'ng'iroq BOSHLANGAN paytdagi operatordan olinadi (`OperatorLog` tarixi bo'yicha) — shuning uchun
jurnal kech kelsa ham to'g'ri odam yoziladi.

Almashish yo'llari: ERP'ga kirish (`user_logged_in`), ERP tugmasi, telefondan tanlash. ERP'dagi oddiy amallar (to'lov, lid…) operatorni ALMASHTIRMAYDI
(ikki qiz bir vaqtda ishlasa ekran sakrab yurmasin). Qo'ng'iroq o'rtasida (kartadan keyin 10 daqiqa) kirish orqali avtomatik almashmaydi.
Har kuni 08:00 da operator tozalanadi: ertalab birinchi kirgan yoki telefondan tanlagan odam operator bo'ladi.
"""

import bisect
import datetime

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.core.models import Status
from apps.core.roles import RoleCode

from .models import CallDevice, OperatorLog

ROLES = (RoleCode.ADMINISTRATOR, RoleCode.ADMINISTRATOR_HISOBCHI)   # telefonda gaplashishi mumkin bo'lgan rollar
CARD_LOCK = datetime.timedelta(minutes=10)                          # qo'ng'iroq kartasi ko'rsatilgandan keyin kirish operatorni almashtirmaydi
RESET_HOUR = 8


def eligible(user):
    return bool(user and user.is_active and user.employment_status == User.Employment.ACTIVE and user.role_id and user.role.code in ROLES)


def candidates(device):
    """Shu telefonda operator bo'la oladigan xodimlar (filial doirasida)."""
    return list(User.objects.filter(role__code__in=ROLES, employment_status=User.Employment.ACTIVE, is_active=True,
                                    branches=device.branch_id).order_by("full_name"))


def devices_for(user):
    """Xodim operator bo'la oladigan ulangan qurilmalar: uning filialidagi faollari."""
    return CallDevice.objects.filter(status=Status.ACTIVE, branch__in=user.branches.all()).exclude(token_hash="")


def set_operator(device, user, source, now=None):
    """Operatorni almashtiradi va tarixga yozadi. Bir xil bo'lsa hech narsa qilmaydi. Qaytaradi: o'zgardimi."""
    now = now or timezone.now()
    if user is not None and not eligible(user):
        return False
    if device.operator_id == (user.pk if user else None):
        return False
    with transaction.atomic():
        OperatorLog.objects.create(device=device, user=user, at=now, source=source)
        CallDevice.objects.filter(pk=device.pk).update(operator=user, operator_at=now)
    device.operator, device.operator_at = user, now
    return True


def choose(device, user_id, at_ms=None, now=None):
    """Telefondan tanlash. `user_id` bo'sh — tozalash. `at_ms` (qo'ng'iroq boshlangan vaqt) oxirgi 2 soatdan eski bo'lmasa shu paytdan boshlab hisoblanadi.
    Qaytaradi: tanlov qabul qilindimi (ro'yxatda bo'lmagan xodim rad etiladi)."""
    now = now or timezone.now()
    user = None
    if user_id:
        user = next((u for u in candidates(device) if str(u.pk) == str(user_id)), None)
        if user is None:
            return False
    when = now
    try:
        stamp = datetime.datetime.fromtimestamp(int(at_ms) / 1000, tz=datetime.UTC)
        if now - datetime.timedelta(hours=2) <= stamp <= now:
            when = stamp
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    if device.operator_id != (user.pk if user else None) or when != now:  # orqaga qo'yilgan tanlov bir xil xodim bo'lsa ham yoziladi — qo'ng'iroq shu paytga tegishli
        with transaction.atomic():
            OperatorLog.objects.create(device=device, user=user, at=when, source=OperatorLog.Source.PHONE)
            CallDevice.objects.filter(pk=device.pk).update(operator=user, operator_at=now)
        device.operator, device.operator_at = user, now
    return True


def on_login(user, now=None):
    """ERP'ga kirganda: xodimning filialidagi telefon(lar)da operator bo'ladi (qo'ng'iroq ekrani hozir ko'rsatilayotgan bo'lsa — almashmaydi)."""
    if not eligible(user):
        return 0
    now = now or timezone.now()
    n = 0
    for device in devices_for(user):
        if device.last_card_at and now - device.last_card_at < CARD_LOCK:
            continue
        n += set_operator(device, user, OperatorLog.Source.LOGIN, now)
    return n


def card_shown(device, now=None):
    """Qo'ng'iroq kartasi so'ralganda belgilanadi (kirish orqali avtomatik almashishni vaqtincha to'xtatish uchun)."""
    now = now or timezone.now()
    if not device.last_card_at or now - device.last_card_at > datetime.timedelta(seconds=30):
        CallDevice.objects.filter(pk=device.pk).update(last_card_at=now)
        device.last_card_at = now


def reset_daily(now=None):
    """Kun boshida (08:00 dan keyin, bir marta) kechagi operatorni tozalaydi. Qaytaradi: tozalangan qurilmalar soni."""
    now = timezone.localtime(now or timezone.now())
    if now.hour < RESET_HOUR:
        return 0
    n = 0
    for device in CallDevice.objects.filter(operator__isnull=False, operator_at__lt=now.replace(hour=RESET_HOUR, minute=0, second=0, microsecond=0)):
        n += set_operator(device, None, OperatorLog.Source.RESET, now)
    return n


def resolver(device, started_from, started_to):
    """Qo'ng'iroq boshlangan vaqt → o'sha paytdagi operator (User yoki None). Tarix bir marta o'qiladi (ingest 500 tagacha qo'ng'iroq)."""
    base = OperatorLog.objects.filter(device=device, at__lte=started_from).order_by("-at").select_related("user").first()
    rows = list(OperatorLog.objects.filter(device=device, at__gt=started_from, at__lte=started_to).order_by("at").select_related("user"))
    times = [r.at for r in rows]

    def at(when):
        i = bisect.bisect_right(times, when)
        if i:
            return rows[i - 1].user
        return base.user if base else None

    return at


def payload(device):
    """Telefon va ERP uchun: joriy operator va tanlash ro'yxati."""
    op = device.operator
    return {"operator": {"id": str(op.pk), "name": op.full_name} if op else None,
            "choices": [{"id": str(u.pk), "name": u.full_name} for u in candidates(device)]}
