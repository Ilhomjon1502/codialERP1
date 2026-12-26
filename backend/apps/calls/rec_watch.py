"""Suhbat yozuvi to'liq emas — xodimlarga darhol Telegram ogohlantirish (buyurtmachi so'rovi 2026-11-20).

Qabul telefonida yozuvni Shizuku orqali ShizuCallRecorder yozadi; Shizuku vaqti-vaqti bilan o'chib qoladi va suhbat o'rtasida yozuv uziladi
yoki fayl bo'sh chiqadi. Qizlar buni kech payqaydi — uzun suhbatlar yo'qoladi. Shuning uchun gaplashilgan qo'ng'iroqdan GRACE daqiqa o'tgach
yozuv bo'lmasa, yoki u suhbatdan sezilarli qisqa bo'lsa, Administrator, Administrator+Hisobchi va Bosh menejerga xabar boradi.
Telefon ilovasi (4.1 dan) yozuvchi o'chganini o'zi ham xabar qiladi (`/calls/ping/?recorder=down`) — `recorder_down` shu zahoti ogohlantiradi.
6.0 dan telefon root qilingan bo'lsa yozuvchi root orqali ishlaydi (Shizuku shart emas) — matnlar ikkala holatni aytadi.
`run_bot` har daqiqada `tick()` ni chaqiradi. Har qo'ng'iroq haqida bir marta (`CallRecord.rec_alert_at`); xabarlar orasida kamida COOLDOWN.
"""

import datetime
import re
from html import escape

from django.db.models import Max, Q
from django.utils import timezone

from apps.core.models import Status

from .models import CallDevice, CallRecord

MIN_TALK = 15                                  # shundan qisqa suhbat — e'tiborga olinmaydi
GRACE = datetime.timedelta(minutes=5)          # suhbat tugagach telefon yozuvni yuklab bo'lishi uchun
WINDOW = datetime.timedelta(hours=3)           # eskirgan qo'ng'iroqlar haqida xabar berilmaydi
COOLDOWN = datetime.timedelta(minutes=10)      # xabarlar orasida (ketma-ket xatolar bitta xabarga jamlanadi)
MAX_LINES = 8
DOWN_GRACE = datetime.timedelta(minutes=2)     # qisqa uzilish (qayta ishga tushirish) uchun xabar berilmaydi
ALIVE = datetime.timedelta(minutes=30)         # telefon shuncha vaqt jim bo'lsa holat eskirgan hisoblanadi
DAY_FROM, DAY_TO = 8, 20                       # «yozuvchi o'chgan» xabari faqat ish vaqtida
BATTERY_LOW = (20, 10)                         # foiz: shundan past va zaryadda bo'lmasa — xabar (har chegara alohida)
SILENT = datetime.timedelta(minutes=20)        # telefon ish vaqtida shuncha jim — o'chgan yoki internetsiz
SILENT_FROM = (8, 30)
SILENT_VERSION = (6, 8)                        # undan eski ilova ekran o'chganda uxlab qoladi — jimligi nosozlik belgisi emas


def shortfall(duration):
    """Yozuv suhbatdan shuncha soniyadan ortiq qisqa bo'lsa — to'liq emas (kiruvchida yozuv 1–2 soniya qisqa bo'ladi, bu normal)."""
    return max(8, round(duration * 0.15))


def _mmss(s):
    return f"{s // 60}:{s % 60:02d}"


def _who(c):
    name = c.student.full_name if c.student_id else (c.contact_name or "")
    return f"{name} (…{c.phone[-4:]})" if name else (f"…{c.phone[-4:]}" if c.phone else "yashirin raqam")


def bad_calls(now):
    """Yozuvi to'liq bo'lmagan, haqida hali xabar berilmagan gaplashilgan qo'ng'iroqlar: [(qo'ng'iroq, eng uzun yozuv soniyasi)]."""
    qs = (CallRecord.objects.filter(rec_alert_at__isnull=True, direction__in=(CallRecord.Direction.INCOMING, CallRecord.Direction.OUTGOING), duration__gte=MIN_TALK,
                                    started_at__gte=now - WINDOW, is_deleted=False)
          .annotate(best=Max("recordings__duration", filter=Q(recordings__is_deleted=False))).select_related("student").order_by("started_at"))
    out = []
    for c in qs:
        if c.started_at + datetime.timedelta(seconds=c.duration) + GRACE > now:
            continue  # telefon yozuvni yuklashga ulgurmagan bo'lishi mumkin
        best = c.best or 0
        if best + shortfall(c.duration) < c.duration:
            out.append((c, best))
    return out


def text(items):
    missing = [c for c, best in items if not best]
    lines = ["⚠️ <b>Suhbat yozuvi ERP'ga kelmadi</b>" if len(missing) == len(items) else "⚠️ <b>Suhbat yozuvi to'liq emas</b>"]
    for c, best in items[:MAX_LINES]:
        t = timezone.localtime(c.started_at).strftime("%H:%M")
        rec = f"yozuv {_mmss(best)}" if best else "yozuv yo'q"
        lines.append(f"• {t} · {c.direction.lower()} · {_who(c)} — suhbat {_mmss(c.duration)}, {rec}")
    if len(items) > MAX_LINES:
        lines.append(f"… va yana {len(items) - MAX_LINES} ta")
    lines.append("")
    # 22–26.12.2026: yozuvlar telefonda to'liq edi, faqat yuklanmagan (papka sozlamasi bo'shab qolgan) — eski matn esa karnayni ayblardi. Ikki holat alohida.
    if missing:
        lines.append("📤 <b>Yozuv kelmagan:</b> u telefonda turgan, lekin yuklanmagan bo'lishi mumkin. Qabul telefonida Codial qo'ng'iroqlar → ⋮ → «Ilova sozlamalari» → "
                     "<b>«Yozuvlarni hozir yuklash»</b>ni bosing, internet borligini tekshiring. Telefondagi yozuv o'chmaydi, keyin ham yuklanadi.")
    if len(missing) < len(items):
        lines.append("✂️ <b>Yozuv qisqa:</b> suhbat o'rtasida uzilgan. Telefonda Magisk → «Superuser»da Codial'ga ruxsat borligini tekshiring; takrorlansa dasturchiga ayting.")
    return "\n".join(lines)


def recorder_down(now):
    """Telefon «yozuvchi o'chdi» degan qurilmalar haqida (qo'ng'iroq yo'qolmasidan oldin) ish vaqtida har 30 daqiqada xabar beradi."""
    from apps.notifications import services as notif

    local = timezone.localtime(now)
    if not DAY_FROM <= local.hour < DAY_TO:
        return
    devices = CallDevice.objects.filter(status=Status.ACTIVE, is_deleted=False, recorder_down_at__lte=now - DOWN_GRACE,
                                        last_seen_at__gte=now - ALIVE).select_related("branch")
    for d in devices:
        since = timezone.localtime(d.recorder_down_at).strftime("%H:%M")
        msg = (f"🔴 <b>Yozuvchi o'chgan</b> — {escape(d.name)} ({since} dan). Hozir qo'ng'iroqlar <b>yozilmayapti</b>.\n\n"
               "Telefondagi «Yozuv o'chgan!» bildirishnomasini bosing. Root qilingan telefonda — Magisk → «Superuser»da Codial'ga ruxsat bering; "
               "root bo'lmasa — <b>Shizuku</b>'ni «Start via Wireless debugging» (Simsiz nosozlikni tuzatish) orqali ishga tushiring, Wi-Fi yoqiq bo'lsin.")
        notif.notify("rec_problem", msg, branch=d.branch, force=True, key=f"recdown:{d.pk}:{local:%Y%m%d%H}:{local.minute // 30}")


def battery(device, level, charging, now=None):
    """Telefon ping'da quvvatini aytadi (ilova 6.8). 24–25.12.2026: telefon quvvati tugab 16 soat o'chiq turgan — SMS ketmagan, buni hech kim bilmagan."""
    from apps.notifications import services as notif

    local = timezone.localtime(now or timezone.now())
    limit = next((x for x in reversed(BATTERY_LOW) if level <= x), None)
    if charging or limit is None or not DAY_FROM <= local.hour < 22:
        return False
    msg = (f"🪫 <b>Qabul telefonining quvvati {level}%</b> — {escape(device.name)}.\nHozir zaryadga qo'ying va tunda ham zaryadda qoldiring: "
           "telefon o'chib qolsa SMS ketmaydi, qo'ng'iroqlar ERP'ga tushmaydi.")
    notif.notify("rec_problem", msg, branch=device.branch, force=True, key=f"battery:{device.pk}:{local:%Y%m%d}:{local.hour // 3}:{limit}")
    return True


def _version(device):
    m = re.match(r"(\d+)\.(\d+)", device.app_version or "")
    return (int(m[1]), int(m[2])) if m else (0, 0)


def phone_silent(now):
    """Telefon ish vaqtida 20 daqiqadan beri serverga murojaat qilmayapti (yakshanbadan tashqari) — 2 soatda bir marta xabar."""
    from apps.notifications import services as notif

    local = timezone.localtime(now)
    if local.weekday() == 6 or (local.hour, local.minute) < SILENT_FROM or local.hour >= DAY_TO:
        return
    for d in CallDevice.objects.filter(status=Status.ACTIVE, is_deleted=False, last_seen_at__lte=now - SILENT).exclude(token_hash="").select_related("branch"):
        if _version(d) < SILENT_VERSION:
            continue
        seen = timezone.localtime(d.last_seen_at)
        since = seen.strftime("%H:%M" if seen.date() == local.date() else "%d.%m %H:%M")
        msg = (f"📴 <b>Qabul telefoni aloqada emas</b> — {escape(d.name)}, oxirgi aloqa {since}.\nTelefon o'chgan, quvvati tugagan yoki internetsiz. "
               "Yoqing, zaryadga qo'ying, Wi-Fi'ni tekshiring. Ungacha SMS ketmaydi; qo'ng'iroq va yozuvlar aloqa tiklangach yuklanadi.")
        notif.notify("rec_problem", msg, branch=d.branch, force=True, key=f"silent:{d.pk}:{local:%Y%m%d}:{local.hour // 2}")


def tick(now=None):
    """Yozuvi to'liq bo'lmagan qo'ng'iroqlar haqida xabar beradi. Qaytaradi: xabarga kirgan qo'ng'iroqlar soni."""
    from apps.notifications import services as notif
    from apps.notifications.models import Outbox

    now = now or timezone.now()
    recorder_down(now)
    phone_silent(now)
    if Outbox.objects.filter(event="rec_problem", key__startswith="recprob:", created_at__gte=now - COOLDOWN).exists():
        return 0
    items = bad_calls(now)
    if not items:
        return 0
    notif.notify("rec_problem", text(items), force=True, key=f"recprob:{now:%Y%m%d%H%M}")
    CallRecord.objects.filter(pk__in=[c.pk for c, _ in items]).update(rec_alert_at=now)
    return len(items)
