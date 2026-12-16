"""Kunlik reja va kechki hisobot botda (buyurtmachi so'rovi 2026-12-16; birinchi xodim — marketolog Ergashali).

- Har kuni (yakshanbadan tashqari) 08:00 — bot `DailyPlanMember` xodimga «Bugun qiladigan ishlaringizni yozing: 1. … 2. …» deb yozadi.
- Xodim shu qolipda (yoki ovozli) javob beradi → Gemini ishlarni ajratadi (ishlamasa — qatorlar bo'yicha) → har ish `StaffTask`
  (kategoriya «Botdan», bajaruvchi va beruvchi — xodimning o'zi, muddat shu kuni 18:30, eslatmasiz). Reja Bosh menejerga boradi.
- 18:30 — «Bugun nimalar qildingiz?» (reja bo'lsa ro'yxati bilan). Javob → Gemini har ishni «bajarildi / bajarilmadi» deb belgilaydi,
  rejada yo'q qilingan ishlar ham qo'shiladi; tilga olinmagan ishlar — «Bajarilmadi». Natija Bosh menejerga.
- Ertasi 08:00 da kechagi hisobotga javob bo'lmasa — Bosh menejerga «javob bermadi».

Bot jarayoni har daqiqada `tick()` ni chaqiradi; kelgan shaxsiy xabar avval `handle_update()` dan o'tadi."""

import datetime
import logging
import re
from html import escape

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.core import audit

from .models import DailyPlan, DailyPlanMember, StaffTask

log = logging.getLogger(__name__)
St = DailyPlan.State
S = StaffTask.Status

MORNING = datetime.time(8, 0)
MORNING_UNTIL = datetime.time(10, 0)  # bot shu oraliqda ishlamay qolsa — kechroq yuborilmaydi
EVENING = datetime.time(18, 30)
EVENING_UNTIL = datetime.time(23, 0)
NEG = re.compile(r"bajarilmad|qilinmad|qilmad|ulgurmad|bajarmad|chiqmad|bo'lmad|bo‘lmad|❌|yo'q|qolib ketd|keyinga|ertaga", re.I)


# ------------------------------------------------------------------ yordamchilar

def _members():
    from apps.notifications.models import TelegramLink

    out = []
    for m in DailyPlanMember.objects.filter(active=True, is_deleted=False, user__employment_status=User.Employment.ACTIVE).select_related("user"):
        link = TelegramLink.objects.filter(user=m.user, chat_id__isnull=False).first()
        if link:
            out.append((m.user, link.chat_id))
    return out


def _send(user, chat_id, text, key):
    """Xodimning o'ziga (tanlovidan qat'i nazar)."""
    from apps.notifications.models import Outbox

    if not Outbox.objects.filter(key=key, chat_id=chat_id).exists():
        Outbox.objects.create(user=user, chat_id=chat_id, event="task", key=key, text=text)


def _to_bm(text, key):
    from apps.notifications import services as notif

    notif.notify("daily_plan", text, key=key)


def _day(d):
    return f"{d:%d.%m.%Y}"


def _tasks(plan):
    return list(plan.tasks.filter(is_deleted=False).order_by("created_at"))


def _lines(text):
    """AI ishlamasa: «1. …» qatorlari, bo'lmasa har qator alohida ish."""
    rows = [r.strip() for r in (text or "").splitlines() if r.strip()]
    numbered = [re.sub(r"^\s*\d+\s*[.)\-:]\s*", "", r) for r in rows if re.match(r"^\s*\d+\s*[.)\-:]", r)]
    return [r for r in (numbered or rows) if r][:20]


def _ai(system, text, audio=None):
    from apps.ai_assistant import providers

    if not providers.configured() and not audio:
        return None
    try:
        return providers.complete_json(system, text or "(ovozli xabar ilova qilingan)", audio=audio, timeout=25)
    except Exception:  # noqa: BLE001 — AI ishlamasa qatorlar bo'yicha
        log.exception("Kunlik reja: AI tahlil qilmadi")
        if audio:
            raise
        return None


PLAN_PROMPT = """Sen xodimning bugungi ish rejasini ro'yxatga ajratasan. Xodim o'zbekcha yozadi (lotin yoki kirill), odatda «1. … 2. …» qolipida.
Har bir alohida ishni qisqa, aniq jumla qilib qaytar (ma'nosini o'zgartirma, o'zingdan ish qo'shma). Ovozli xabar bo'lsa — avval matnga aylantir.
Faqat JSON qaytar: {"transcript": "xodim aytgan matn", "items": ["1-ish", "2-ish"]}. Xabar ish rejasi bo'lmasa — items bo'sh ro'yxat."""

REPORT_PROMPT = """Sen xodimning kechki hisobotini tahlil qilasan. Unga ertalab yozgan ishlari raqamlangan ro'yxati beriladi va kechki javobi.
Har bir ish uchun: bajarildimi (true/false) va qisqa izoh (xodim aytgan natija yoki sabab, bo'lmasa bo'sh). Xodim ishni tilga olmagan bo'lsa — "mentioned": false.
Rejada yo'q, lekin xodim bugun qilganini aytgan ishlar — "extra" ga. Ovozli xabar bo'lsa — avval matnga aylantir.
Faqat JSON: {"transcript": "...", "results": [{"n": 1, "done": true, "mentioned": true, "comment": ""}], "extra": [{"title": "...", "done": true, "comment": ""}]}"""


# ------------------------------------------------------------------ jadval

def tick(now=None):
    now = now or timezone.now()
    local = timezone.localtime(now)
    today, t = local.date(), local.time()
    if today.isoweekday() == 7:  # yakshanba — dam olish kuni, hech qanday xabar yo'q (shanbaning javobsizi dushanba 8:00 da)
        return
    if MORNING <= t < MORNING_UNTIL:
        _close_yesterday(today)
        for user, chat in _members():
            plan, _ = DailyPlan.objects.get_or_create(user=user, date=today)
            if plan.state == St.NEW:
                _send(user, chat, (f"🌅 <b>Xayrli tong, {escape(user.full_name)}!</b>\n"
                                   "Bugun qiladigan ishlaringizni shu qolipda yozing:\n\n1. manabu ish\n2. manabu ish\n\n"
                                   "<i>Ovozli xabar ham bo'ladi. Kechqurun 18:30 da natijasini so'rayman.</i>"), f"dp:{plan.pk}:m")
                DailyPlan.objects.filter(pk=plan.pk).update(state=St.ASKED, asked_at=now)
    if EVENING <= t < EVENING_UNTIL:
        for user, chat in _members():
            plan, _ = DailyPlan.objects.get_or_create(user=user, date=today)
            if plan.state in (St.NEW, St.ASKED, St.PLANNED):
                tasks = _tasks(plan)
                if tasks:
                    body = "\n".join(f"{i}. {escape(x.title)}" for i, x in enumerate(tasks, 1))
                    text = (f"🌇 <b>Bugun nimalar qildingiz?</b>\nErtalabki rejangiz:\n{body}\n\n"
                            "Har biriga shu qolipda javob yozing:\n1. bajarildi — natija\n2. bajarilmadi — sababi\n"
                            "Rejada bo'lmagan qilgan ishlaringizni ham qo'shing.")
                else:
                    text = ("🌇 <b>Bugun nimalar qildingiz?</b>\nQilgan ishlaringizni shu qolipda yozing:\n\n"
                            "1. manabu ish — natija\n2. manabu ish — bajarilmadi, sababi")
                _send(user, chat, text, f"dp:{plan.pk}:e")
                DailyPlan.objects.filter(pk=plan.pk).update(state=St.REPORT_ASKED, report_asked_at=now)


def _close_yesterday(today):
    for plan in DailyPlan.objects.filter(date__lt=today, state__in=[St.ASKED, St.PLANNED, St.REPORT_ASKED]).select_related("user"):
        DailyPlan.objects.filter(pk=plan.pk).update(state=St.MISSED)
        n = len(_tasks(plan))
        extra = f" Rejada {n} ta ish bor edi — «Topshiriqlar»da ochiq turibdi." if n else ""
        _to_bm(f"⚠️ <b>{escape(plan.user.full_name)}</b> {_day(plan.date)} kungi hisobotga javob bermadi.{extra}", f"dp:{plan.pk}:x")


# ------------------------------------------------------------------ javoblar

def _active_plan(user, now):
    today = timezone.localtime(now).date()
    return (DailyPlan.objects.filter(user=user, date__gte=today - datetime.timedelta(days=1),
                                     state__in=[St.ASKED, St.PLANNED, St.REPORT_ASKED])
            .order_by("-date").first())


def handle_update(msg, now=None):
    """Shaxsiy chatdagi xabar. True — kunlik rejaga javob sifatida qabul qilindi (run_bot boshqa ishlov bermaydi)."""
    from apps.notifications import services as bot
    from apps.notifications.models import TelegramLink

    chat = (msg.get("chat") or {}).get("id")
    text = (msg.get("text") or "").strip()
    voice = msg.get("voice") or msg.get("audio")
    if not chat or (not text and not voice) or text.startswith("/"):
        return False
    link = TelegramLink.objects.filter(chat_id=chat, user__employment_status=User.Employment.ACTIVE).select_related("user").first()
    if not link or not DailyPlanMember.objects.filter(user=link.user, active=True, is_deleted=False).exists():
        return False
    now = now or timezone.now()
    plan = _active_plan(link.user, now)
    if plan is None:
        return False
    try:
        audio = (bot.download_file(voice["file_id"]), voice.get("mime_type") or "audio/ogg") if voice else None
        reply = (take_report if plan.state == St.REPORT_ASKED else take_plan)(plan, text, audio=audio, now=now)
    except Exception:  # noqa: BLE001 — bot to'xtamasin
        log.exception("Kunlik reja javobida xato")
        reply = "⚠️ Javobni tushunib bo'lmadi (ovozli xabar AI orqali o'qiladi). Yozma ko'rinishda yuboring: 1. … 2. …"
    bot.api("sendMessage", chat_id=chat, text=reply, parse_mode="HTML")
    return True


@transaction.atomic
def _new_task(plan, title, now, status=S.OPEN, comment=""):
    user = plan.user
    due = timezone.make_aware(datetime.datetime.combine(plan.date, EVENING))
    t = StaffTask.objects.create(title=title[:200], assignee=user, created_by=user, updated_by=user, due_at=due,
                                 remind_assignee=False, remind_giver=False, remind_every=0, source=StaffTask.Source.BOT, plan=plan)
    audit.log_create(user, t)
    if status != S.OPEN:
        _close(t, status, comment, now)
    return t


def _close(task, status, comment, now):
    before = audit.snapshot(task)
    task.status, task.done_comment, task.updated_by = status, (comment or "").strip()[:1000], task.assignee
    task.done_at = now
    task.save()
    audit.log_update(task.assignee, task, before, detail=f"{status} (kunlik hisobot)")


def take_plan(plan, text, audio=None, now=None):
    now = now or timezone.now()
    out = _ai(PLAN_PROMPT, text, audio)
    items = [str(x).strip() for x in (out or {}).get("items") or [] if str(x).strip()] if out else _lines(text)
    transcript = str((out or {}).get("transcript") or text).strip()
    if not items:
        return "Ishlar ro'yxatini topa olmadim. Shu qolipda yozing:\n1. manabu ish\n2. manabu ish"
    first = plan.state == St.ASKED
    for title in items[:20]:
        _new_task(plan, title, now)
    plan.plan_text = (plan.plan_text + "\n\n" if plan.plan_text else "") + transcript
    plan.state, plan.planned_at = St.PLANNED, plan.planned_at or now
    plan.save(update_fields=["plan_text", "state", "planned_at"])
    tasks = _tasks(plan)
    body = "\n".join(f"{i}. {escape(x.title)}" for i, x in enumerate(tasks, 1))
    who = escape(plan.user.full_name)
    _to_bm(f"📝 <b>{who} — {"bugungi reja" if first else "rejaga qo'shimcha"}</b> ({_day(plan.date)})\n{body}", f"dp:{plan.pk}:p{len(tasks)}")
    return (f"✅ Rejangiz yozildi ({len(tasks)} ta ish, «Topshiriqlar» bo'limida «Botdan»):\n{body}\n\n"
            "Yana ish qo'shmoqchi bo'lsangiz — shu yerga yozing. 18:30 da natijasini so'rayman.")


def take_report(plan, text, audio=None, now=None):
    now = now or timezone.now()
    tasks = [t for t in _tasks(plan) if t.status == S.OPEN]
    listing = "\n".join(f"{i}. {t.title}" for i, t in enumerate(tasks, 1)) or "(reja yozilmagan)"
    out = _ai(REPORT_PROMPT, f"Ertalabki ro'yxat:\n{listing}\n\nKechki javob:\n{text or '(ovozli)'}", audio)
    results, extra = {}, []
    if out:
        for r in out.get("results") or []:
            try:
                n = int(r.get("n"))
            except (TypeError, ValueError):
                continue
            if r.get("mentioned", True):
                results[n] = (bool(r.get("done")), str(r.get("comment") or "").strip())
        extra = [(str(x.get("title") or "").strip(), bool(x.get("done", True)), str(x.get("comment") or "").strip())
                 for x in out.get("extra") or [] if isinstance(x, dict) and str(x.get("title") or "").strip()]
        transcript = str(out.get("transcript") or text).strip()
    else:  # AI yo'q — «N. …» qatorlari rejadagi N-ishga, qolganlari — yangi ish; inkor so'zi bo'lsa — bajarilmadi
        transcript = text
        for row in [r.strip() for r in text.splitlines() if r.strip()]:
            m = re.match(r"^\s*(\d+)\s*[.)\-:]\s*(.*)$", row)
            body = m.group(2) if m else row
            done = not NEG.search(body)
            if m and 1 <= int(m.group(1)) <= len(tasks) and int(m.group(1)) not in results:
                results[int(m.group(1))] = (done, body)
            elif body:
                extra.append((body, done, ""))
    if not results and not extra:
        return "Javobingizni tushunmadim. Shu qolipda yozing:\n1. bajarildi — natija\n2. bajarilmadi — sababi"
    lines = []
    for i, t in enumerate(tasks, 1):
        done, comment = results.get(i, (False, "hisobotda aytilmadi"))
        _close(t, S.DONE if done else S.FAILED, comment, now)
    for title, done, comment in extra[:20]:
        _new_task(plan, title, now, S.DONE if done else S.FAILED, comment)
    plan.report_text, plan.state, plan.reported_at = transcript, St.DONE, now
    plan.save(update_fields=["report_text", "state", "reported_at"])
    all_tasks = _tasks(plan)
    for t in all_tasks:
        mark = "✅" if t.status == S.DONE else "❌"
        note = f" — <i>{escape(t.done_comment)}</i>" if t.done_comment else ""
        lines.append(f"{mark} {escape(t.title)}{note}")
    ok = sum(1 for t in all_tasks if t.status == S.DONE)
    summary = "\n".join(lines)
    _to_bm(f"📊 <b>{escape(plan.user.full_name)} — kun yakuni</b> ({_day(plan.date)})\nBajarildi: {ok}/{len(all_tasks)}\n\n{summary}",
           f"dp:{plan.pk}:r")
    return f"👍 Rahmat! Hisobot yozildi — bajarildi {ok}/{len(all_tasks)}:\n{summary}"

