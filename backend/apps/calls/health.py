"""Qo'ng'iroq tahlili quvurining o'z-o'zini tekshirishi (2026-12-17): dasturchi yonida bo'lmasa ham server nosozlikni topadi, jurnalga yozadi va xabar beradi.

`findings()` — hozirgi nosozliklar [(kalit, matn)]; buyruq `call_coach --health` ularni `KALIT|matn` qatorlari qilib chiqaradi, `deploy/coach_watch.sh` (cron, har 10 daqiqada)
ularni /var/log/codial-coach.log ga yozadi va Telegram'ga (ALERT_TELEGRAM_CHAT) yuboradi. `status()` — ertasi kuni «nima bo'ldi» degan savolga bir qarashda javob.
"""

import datetime

from django.conf import settings
from django.utils import timezone

from apps.ai_assistant import providers
from apps.notifications.models import Outbox

from . import analysis, claims, coach
from .models import CallAnalysis

H = datetime.timedelta
WORK_HOURS = (8, 23)          # navbat qotib qolgani shu soatlarda tekshiriladi (tunda qo'ng'iroq kam)
IDLE_AFTER = H(minutes=45)    # navbat bor-u, shuncha vaqt hech qanday tahlil urinishi bo'lmasa — qotib qolgan
LATE_AFTER = (19, 10)         # kunlik xulosa shundan keyin ham yuborilmagan bo'lsa — kechikkan
OUTBOX_AFTER = H(minutes=15)  # Telegram navbati shuncha vaqt yuborilmasa — nosoz
S = CallAnalysis.State


def _err(qs):
    e = qs.exclude(error="").order_by("-finished_at").values_list("error", flat=True).first()
    return (e or "xato matni yo'q")[:140]


def findings(now=None):
    now = now or timezone.now()
    local = timezone.localtime(now)
    out = []
    if not settings.CALL_COACH:
        return out
    if not providers.configured():
        out.append(("ai_key", "Gemini kaliti sozlanmagan — qo'ng'iroqlar tahlil qilinmayapti"))
    recent = CallAnalysis.objects.filter(finished_at__gte=now - H(hours=2))
    failed = recent.filter(status=S.FAILED)
    if failed.count() >= 3 and not recent.filter(status__in=(S.DONE, S.SKIPPED)).exists():
        out.append(("gemini_down", f"Gemini tahlili 2 soatda {failed.count()} marta xato berdi, birortasi ham o'tmadi. Oxirgi xato: {_err(failed)}"))
    queue = analysis.pending(now, limit=100)
    if queue and WORK_HOURS[0] <= local.hour < WORK_HOURS[1]:
        last = CallAnalysis.objects.exclude(status=S.PROCESSING).order_by("-finished_at").values_list("finished_at", flat=True).first()
        stale = CallAnalysis.objects.filter(status=S.PROCESSING, started_at__lt=now - analysis.STALE_AFTER).count()
        if not last or now - last > IDLE_AFTER:
            out.append(("queue_stuck", f"{len(queue)} ta qo'ng'iroq tahlil kutyapti, lekin {int((now - last).total_seconds() // 60) if last else '—'} daqiqadan beri tahlil urinishi yo'q "
                                       f"(cron `call_coach --analyze` ishlamayapti?)" + (f"; {stale} ta tahlil «jarayonda» qolib ketgan" if stale else "")))
    backup = [a for a in CallAnalysis.objects.filter(status__in=(S.DONE, S.SKIPPED), finished_at__gte=now - H(hours=24)) if analysis.degraded(a)]
    if backup:
        out.append(("info_degraded", f"{len(backup)} ta tahlil zaxira (lite) model bilan qilindi: asosiy model ({settings.CALL_COACH_MODEL}) bepul kunlik limiti tugagan. "
                                     "Sifat past bo'lishi mumkin; Google AI loyihasida to'lovni yoqsangiz limit olib tashlanadi."))
    gave_up = CallAnalysis.objects.filter(status=S.FAILED, result__attempts__gte=analysis.MAX_ATTEMPTS, finished_at__gte=now - H(hours=24))
    if gave_up.exists():
        out.append(("gave_up", f"{gave_up.count()} ta qo'ng'iroq {analysis.MAX_ATTEMPTS} urinishdan keyin ham tahlil qilinmadi. Xato: {_err(gave_up)}"))
    bad_claims = [a for a in CallAnalysis.objects.filter(finished_at__gte=now - H(hours=6), status__in=(S.DONE, S.SKIPPED))
                  if ((a.result or {}).get("claims") or {}).get("error")]
    if len(bad_claims) >= 3:
        out.append(("claims_error", f"Va'dalarni ajratish {len(bad_claims)} marta xato berdi: {bad_claims[-1].result['claims']['error'][:120]}"))
    if (local.hour, local.minute) >= LATE_AFTER and coach.due(now):
        start = timezone.make_aware(datetime.datetime.combine(local.date(), datetime.time.min))
        waiting = CallAnalysis.objects.filter(status__in=(S.DONE, S.SKIPPED), digest_at__isnull=True, finished_at__lte=now,
                                              call__started_at__gte=start - H(days=2)).count()
        if waiting:
            who = coach.recipients()
            out.append(("digest_late", f"Kunlik xulosa 19:00 da yuborilmadi: {waiting} ta tayyor tahlil kutyapti" + ("" if who else " (botga ulangan Bosh menejer/Asoschi yo'q)")))
    stuck = Outbox.objects.filter(status=Outbox.Status.PENDING, created_at__lt=now - OUTBOX_AFTER)
    if stuck.exists():
        out.append(("outbox", f"Telegram xabarlari yuborilmayapti: {stuck.count()} ta xabar {int(OUTBOX_AFTER.total_seconds() // 60)} daqiqadan ortiq navbatda. Xato: "
                              f"{(stuck.order_by('created_at').values_list('error', flat=True).first() or 'noma`lum')[:120]}"))
    return out


# Gemini narxlari, USD / 1 mln token (kirish, chiqish) — ai.google.dev narx sahifasi, 2026-12-17. Kalit — model nomining boshlanishi.
# 3.x Flash: 31.12.2026 gacha aksiya narxi, 01.01.2027 dan ikki baravar.
PRICES = {"gemini-3.8-flash": (0.75, 3.75), "gemini-3.7-flash": (0.75, 3.75), "gemini-3.6-flash": (0.75, 3.75),
          "gemini-3.5-flash-lite": (0.30, 2.50), "gemini-3.1-flash-lite": (0.50, 1.50)}  # 3.1-lite kirishi audio uchun
PROMO_END = datetime.date(2026, 12, 31)


def cost_line(since, today=None):
    """Oxirgi 24 soatdagi haqiqiy token sarfi va taxminiy narxi (tahlil + va'dalarni ajratish). Narxi noma'lum model hisobga kirmaydi."""
    today = today or timezone.localdate()
    k = 2 if today > PROMO_END else 1
    tin = tout = 0
    usd = 0.0
    unknown = 0
    items = []
    for a in CallAnalysis.objects.filter(finished_at__gte=since, status__in=(S.DONE, S.SKIPPED)):
        r = a.result or {}
        items += [(r.get("usage"), a.model), ((r.get("claims") or {}).get("usage"), (r.get("claims") or {}).get("model", ""))]
    for usage, model in items:
        if not usage:
            continue
        tin, tout = tin + usage.get("in", 0), tout + usage.get("out", 0)
        price = next((v for m, v in PRICES.items() if model.startswith(m)), None)
        if price is None:
            unknown += 1
            continue
        mult = k if "flash-lite" not in model else 1
        usd += (usage.get("in", 0) * price[0] + usage.get("out", 0) * price[1]) * mult / 1e6
    if not tin and not tout:
        return "Token sarfi: hali yozilmagan (yangi tahlillardan boshlab)"
    return f"Token sarfi (24 soat): kirish {tin:,}, chiqish {tout:,} → taxminan ${usd:.2f}" + (f" ({unknown} ta so'rov narxi noma'lum modelda)" if unknown else "")


def status(now=None):
    """Bir qarashda holat (matn qatorlari): oxirgi 24 soat."""
    now = now or timezone.now()
    since = now - H(hours=24)
    qs = CallAnalysis.objects.filter(created_at__gte=since)
    by = {}
    for st in qs.values_list("status", flat=True):
        by[st] = by.get(st, 0) + 1
    items = [c for a in CallAnalysis.objects.filter(status__in=(S.DONE, S.SKIPPED), finished_at__gte=since) for c in ((a.result or {}).get("claims") or {}).get("items", [])]
    verdicts = {}
    for c in items:
        verdicts[c.get("verdict", "—")] = verdicts.get(c.get("verdict", "—"), 0) + 1
    sent = CallAnalysis.objects.filter(digest_at__gte=since).count()
    pending = len(analysis.pending(now, limit=500))
    todo_claims = len(claims.pending(now, limit=500))
    lines = [f"Tahlillar (24 soat): {dict(by) or 'yo`q'}", f"Navbatda: {pending} ta qo'ng'iroq, {todo_claims} ta tahlilda va'dalar hali ajratilmagan",
             f"Kunlik xabarga kiritilgan: {sent} ta", f"Va'dalar tekshiruvi: {verdicts or 'yo`q'}"]
    lines.append(cost_line(since))
    last_err = qs.filter(status=S.FAILED).exclude(error="").order_by("-finished_at").values_list("error", flat=True).first()
    if last_err:
        lines.append(f"Oxirgi tahlil xatosi: {last_err[:200]}")
    found = findings(now)
    lines += [f"⚠️ {k}: {t}" for k, t in found] or ["Nosozlik topilmadi"]
    return lines
