"""Qo'ng'iroq tahlili natijalarini Telegram'ga yuborish (buyurtmachi so'rovi 2026-12-17).

1. `digest()` — har kuni 19:00 (cron: `call_coach --send`): Bosh menejerga qisqa xulosa, keyin sotuv qo'ng'iroqlarining audiosi va har biriga izoh.
   Asoschiga — audiosiz, BITTA umumiy xulosa (`founder_text`, buyurtmachi qarori 2026-12-26). Bosh menejerdagi izoh
   (ball, kuchli tomon, yaxshilash, tayyor jumla, qizil bayroqlar). Bu SINOV davri: Gemini qanchalik yaxshi tahlil qilishini ko'rish uchun xodimlarga hali
   yuborilmaydi. Xulosada Gemini sifati ham chiqadi (iqtiboslar tasdiqlangan ulushi, qamrov) — buyurtmachi shu bilan baholaydi.
2. `agent_checks()` — suhbatda eshitilgan ism qo'ng'iroqdagi operatordan farq qilsa, Bosh menejerga audio + tugmalar («✅ Robiya» / «❌ Oyjamol qolsin»).
   `run_bot` har daqiqada chaqiradi; tugma `cn:` callback (`on_callback`).
"""

import datetime
import logging
from html import escape

from django.conf import settings
from django.utils import timezone

from apps.accounts.models import User
from apps.core import audit
from apps.core.roles import RoleCode
from apps.notifications import services as tg
from apps.notifications.models import TelegramLink

from . import analysis, claims, ig_audio, verify
from .models import CallAnalysis, CallRecord
from .services import audio_ext

log = logging.getLogger(__name__)
MAX_CALLS = 15            # kuniga yuboriladigan audio soni (ko'p bo'lsa — qizil bayroq, eng past va eng yuqori ballar)
VOICE_EXT = ("ogg", "opus", "oga")
TOP = (RoleCode.BOSH_MENEJER, RoleCode.ADMIN)
DIGEST_AT = (19, 0)       # kunlik xulosa shu vaqtdan boshlab, kuniga BIR marta (keyin tugagan tahlillar ertasi kunga qoladi)


def recipients(roles=(RoleCode.BOSH_MENEJER, RoleCode.ASOSCHI)):
    """Botga ulangan faol xodimlar: [(user, chat_id)]."""
    links = TelegramLink.objects.filter(chat_id__isnull=False, user__employment_status=User.Employment.ACTIVE, user__role__code__in=roles).select_related("user__role")
    return [(lk.user, lk.chat_id) for lk in links]


def _mmss(s):
    return f"{int(s) // 60}:{int(s) % 60:02d}"


def _who(call):
    if call.student_id:
        return escape(call.student.full_name)
    if call.lead_id:
        return escape(call.lead.student.full_name)
    if call.parent_id:
        return escape(" ".join(x for x in (call.parent.first_name, call.parent.last_name) if x) or "Ota-ona")
    return escape(call.contact_name) if call.contact_name else (f"…{call.phone[-4:]}" if call.phone else "yashirin raqam")


def _local(dt):
    return timezone.localtime(dt)


def _agent(call):
    return escape(call.agent.full_name) if call.agent_id else "aniqlanmadi"


# ---------------------------------------------------------------- sotuv qo'ng'irog'i kartasi

def head(an):
    c = an.call
    score = f"{an.score}/100" if an.score is not None else "ball yo'q"
    backup = f"\n⚠️ zaxira model ({escape(an.model)}) — kuchli model limiti tugagan, sifat past bo'lishi mumkin" if analysis.degraded(an) else ""
    return (f"🎙 <b>{_local(c.started_at):%H:%M}</b> · {_who(c)} · {_mmss(c.duration)}\n"
            f"👩‍💼 {_agent(c)} · {analysis.PURPOSES.get(an.purpose, '—')} · <b>{score}</b>{backup}")[:1024]


def detail(an):
    r = an.result or {}
    lines = []
    crit = [x for x in r.get("criteria", []) if x["status"] != "not_assessable"]
    if crit:
        lines.append("<b>Mezonlar:</b> " + " · ".join(f"{analysis.LABELS[x['status']]}{x['label'].split()[0]} {x['score']}/{x['max']}" for x in crit))
    if r.get("coverage") == "partial":
        lines.append("⚠️ Yozuv to'liq emas — umumiy ball qo'yilmadi")
    if r.get("summary"):
        lines.append(f"📝 {escape(r['summary'])}")
    lines += claim_lines(an)
    fb = r.get("feedback", {})
    if fb.get("strength"):
        lines.append(f"✅ <b>Yaxshi chiqqan:</b> {escape(fb['strength'])}")
    if fb.get("improvement"):
        lines.append(f"🔧 <b>Keyingi safar:</b> {escape(fb['improvement'])}")
    if fb.get("suggested_phrase"):
        lines.append(f"💬 <b>Sinab ko'ring:</b> «{escape(fb['suggested_phrase'])}»")
    nxt = r.get("next_step", {})
    lines.append(f"➡️ <b>Keyingi qadam:</b> {escape(nxt['description']) if nxt.get('agreed') and nxt.get('description') else 'kelishilmagan'}")
    for f in r.get("red_flags", []):
        lines.append(f"🚩 <b>{escape(f['label'])}</b>" + (f" [{_mmss(f['t'])}] «{escape(f['quote'])}»" if f.get("quote") else " (iqtibos tasdiqlanmadi)"))
    ev = [(x["label"], e) for x in crit for e in x["evidence"][:1] if x["status"] != "missing"][:2]
    for label, e in ev:
        lines.append(f"▫️ {escape(label.split()[0])} [{_mmss(e['t'])}]: «{escape(e['quote'])}»")
    return "\n".join(lines)[:3900]


# ---------------------------------------------------------------- va'da ↔ tizim

def _items(an):
    return ((an.result or {}).get("claims") or {}).get("items") or []


def _problems(an):
    return [c for c in _items(an) if c.get("verdict") in (verify.WARN, verify.MISSING)]


def _claim_text(c):
    day = f"{c['date'][8:]}.{c['date'][5:7]}" if c.get("date") else ""
    bits = " · ".join(x for x in (c.get("course"), day, c.get("time")) if x)
    return f"{verify.ICONS.get(c.get('verdict'), '▫️')} {claims.KINDS.get(c.get('kind'), c.get('kind'))}" + (f" ({escape(bits)})" if bits else "") + f" — {escape(c.get('note', ''))}"


def claim_lines(an):
    """Suhbatdagi va'dalar va tizim holati (qo'ng'iroq kartasida)."""
    items = _items(an)
    if not items:
        return []
    lines = ["🔎 <b>Suhbatdagi va'da ↔ tizim:</b>"]
    for c in items:
        lines.append(_claim_text(c))
        if c.get("verdict") in (verify.WARN, verify.MISSING) and c.get("quote"):
            lines.append(f"   «{escape(c['quote'])}» [{_mmss(c.get('t', 0))}]")
    return lines


def problems_text(rows):
    """Barcha tahlillardagi nomuvofiq va'dalar (sotuv bo'lmaganlari ham) — bitta xabarda, Bosh menejer bir qarashda ko'rsin."""
    blocks = []
    for a in sorted(rows, key=lambda a: a.call.started_at):
        bad = _problems(a)
        if bad:
            blocks.append(f"🕒 <b>{_local(a.call.started_at):%d.%m %H:%M}</b> · {_who(a.call)} · 👩‍💼 {_agent(a.call)}\n" + "\n".join(_claim_text(c) for c in bad))
    if not blocks:
        return ""
    return ("⚠️ <b>Aytilgan va'da tizimda topilmadi yoki farq qiladi</b>\n\n" + "\n\n".join(blocks))[:4000]


def due(now=None):
    """Kunlik xulosa vaqti keldimi va bugun hali yuborilmaganmi."""
    local = timezone.localtime(now or timezone.now())
    if (local.hour, local.minute) < DIGEST_AT:
        return False
    start = timezone.make_aware(datetime.datetime.combine(local.date(), datetime.time.min))
    return not CallAnalysis.objects.filter(digest_at__gte=start).exists()


# ---------------------------------------------------------------- 19:00 xulosa

def pick(items):
    """Ko'p bo'lsa: qizil bayroqlilar, eng past ballilar va eng yuqori uch ball; vaqt bo'yicha tartiblanadi."""
    if len(items) <= MAX_CALLS:
        return sorted(items, key=lambda a: a.call.started_at)
    flagged = [a for a in items if (a.result or {}).get("red_flags") or _problems(a)]
    rest = sorted((a for a in items if a not in flagged), key=lambda a: (a.score is None, a.score if a.score is not None else 0))
    chosen = flagged[:MAX_CALLS]
    chosen += [a for a in rest[:MAX_CALLS - len(chosen) - 3]]
    chosen += [a for a in reversed(rest) if a not in chosen][: MAX_CALLS - len(chosen)]
    return sorted(chosen, key=lambda a: a.call.started_at)


def summary_text(day, rows, queued):
    sales = [a for a in rows if a.is_sales]
    other = [a for a in rows if not a.is_sales]
    failed = CallAnalysis.objects.filter(status=CallAnalysis.State.FAILED, created_at__date=day).count()
    lines = [f"📞 <b>Qo'ng'iroqlar AI tahlili — {day:%d.%m.%Y}</b>",
             f"Tahlil qilindi: {len(rows)} ta (sotuv {len(sales)}, boshqa {len(other)})" + (f" · xato {failed}" if failed else "") + (f" · navbatda {queued}" if queued else "")]
    scored = [a.score for a in sales if a.score is not None]
    if scored:
        lines.append(f"Sotuv ballari: o'rtacha <b>{round(sum(scored) / len(scored))}</b> (eng past {min(scored)}, eng yuqori {max(scored)})")
    by = {}
    for a in sales:
        by.setdefault(_agent(a.call), []).append(a.score)
    for name, scores in by.items():
        got = [s for s in scores if s is not None]
        lines.append(f"• {name}: {len(scores)} ta sotuv" + (f", o'rtacha {round(sum(got) / len(got))}" if got else ""))
    if other:
        kinds = {}
        for a in other:
            kinds[analysis.PURPOSES.get(a.purpose, "Boshqa").split(" (")[0]] = kinds.get(analysis.PURPOSES.get(a.purpose, "Boshqa").split(" (")[0], 0) + 1
        lines.append("Sotuv emas: " + ", ".join(f"{k} {v}" for k, v in kinds.items()))
    flags = sum(len((a.result or {}).get("red_flags", [])) for a in sales)
    if flags:
        lines.append(f"🚩 Qizil bayroq: {flags} ta — quyidagi qo'ng'iroqlarda belgilangan, tinglab tekshiring")
    cl = verify.counts([c for a in rows for c in _items(a)])
    if sum(cl.values()):
        unknown = f" · ▫️ {cl['unknown']}" if cl["unknown"] else ""
        lines.append(f"🔎 Va'dalar tizim bilan solishtirildi: {sum(cl.values())} ta — ✅ {cl['ok']} · 🟡 {cl['warn']} · ❌ {cl['missing']}{unknown}")
    q = [a.result.get("checks", {}) for a in rows]
    total, ok = sum(x.get("quotes_total", 0) for x in q), sum(x.get("quotes_verified", 0) for x in q)
    full = sum(1 for a in rows if a.coverage == "full")
    models = {}
    for a in rows:
        models[a.model or "—"] = models.get(a.model or "—", 0) + 1
    if len(models) > 1 or any(analysis.degraded(a) for a in rows):
        lines.append("🤖 Modellar: " + ", ".join(f"{escape(m)} {n}" for m, n in models.items()) + " (asosiy model limiti tugagan bo'lsa, zaxira lite model ishlaydi)")
    if total:
        lines.append(f"🔬 <b>Gemini sifati:</b> iqtiboslar transkriptda tasdiqlandi {ok}/{total} ({round(ok * 100 / total)}%) · yozuv to'liq {full}/{len(rows)}")
    if len(sales) > MAX_CALLS:
        lines.append(f"Quyida {MAX_CALLS} ta qo'ng'iroq (qizil bayroqlilar, eng past va eng yuqori ballilar).")
    lines.append("<i>Sinov davri: tahlil faqat sizga ko'rinadi, xodimlarga yuborilmaydi. Ball — murabbiylik signali, yakuniy hukm emas.</i>")
    return "\n".join(lines)[:4000]


OBJECTIONS = {"price": "narx qimmat", "think": "o'ylab ko'raman", "not_needed": "kerak emas", "no_money": "puli yo'q", "competitor": "boshqa markaz",
              "trust": "ishonchsizlik", "not_today": "bugun emas", "discount": "chegirma so'radi", "other": "boshqa"}
GOOD, FAIR = 75, 55       # o'rtacha ball: shundan yuqori — yaxshi, shundan past — e'tibor kerak


def _criteria_rank(sales):
    """Mezonlar bo'yicha o'rtacha natija (%), kuchlisidan zaifiga: [(nomi, foiz)]. Baholab bo'lmagan mezonlar hisobga olinmaydi."""
    total = {}
    for a in sales:
        for c in (a.result or {}).get("criteria", []):
            if c.get("status") != "not_assessable" and c.get("max"):
                got = total.setdefault(c["label"], [0, 0])
                got[0], got[1] = got[0] + c["score"], got[1] + c["max"]
    return sorted(((label, round(s * 100 / m)) for label, (s, m) in total.items()), key=lambda x: -x[1])


def founder_text(day, rows):
    """Asoschiga kunlik hisobotga qo'shimcha bitta xulosa: qo'ng'iroqlar qanday o'tdi, nima yaxshi, nimaga e'tibor kerak. Audio, mijoz ismi va raqami yo'q."""
    start = timezone.make_aware(datetime.datetime.combine(day, datetime.time.min))
    talked = CallRecord.objects.filter(started_at__gte=start, started_at__lt=start + datetime.timedelta(days=1), duration__gt=0, is_deleted=False,
                                       direction__in=(CallRecord.Direction.INCOMING, CallRecord.Direction.OUTGOING)).count()
    older = sum(1 for a in rows if timezone.localdate(a.call.started_at) < day)
    sales = [a for a in rows if a.is_sales]
    scores = [a.score for a in sales if a.score is not None]
    avg = round(sum(scores) / len(scores)) if scores else None
    agreed = sum(1 for a in sales if (a.result or {}).get("next_step", {}).get("agreed"))
    rank = _criteria_rank(sales)
    flags = sum(len((a.result or {}).get("red_flags", [])) for a in rows)
    cl = verify.counts([c for a in rows for c in _items(a)])
    broken = cl["warn"] + cl["missing"]

    lines = [f"📞 <b>Qo'ng'iroqlar xulosasi — {day:%d.%m.%Y}</b>",
             f"Bugun {talked} ta suhbat bo'ldi. Tahlil qilindi: {len(rows)} ta" + (f" (shundan {older} tasi oldingi kunlardan)" if older else "")
             + f", sotuv suhbati — {len(sales)} ta."]
    if sales:
        lines.append(f"➡️ Keyingi qadam kelishildi: {agreed}/{len(sales)} ta sotuv suhbatida.")
    ig = sum(1 for a in rows if ig_audio.find_inbox(a.call))
    if ig:
        lines.append(f"📲 Instagram/Facebook lidlari bilan: {ig} ta suhbat.")
    by = {}
    for a in sales:
        by.setdefault(_agent(a.call), []).append(a.score)
    if by:
        lines.append("")
        lines.append("<b>Xodimlar</b>")
        for name, got in sorted(by.items(), key=lambda x: -len(x[1])):
            ok = [s for s in got if s is not None]
            lines.append(f"• {name}: {len(got)} ta sotuv suhbati" + (f", o'rtacha {round(sum(ok) / len(ok))}/100" if ok else ""))
    if len(rank) > 1:
        lines.append("")
        lines.append(f"💪 Kuchli tomon: {escape(rank[0][0])} ({rank[0][1]}%)")
        lines.append(f"🔧 Zaif tomon: {escape(rank[-1][0])} ({rank[-1][1]}%)")
    obj = {}
    for a in sales:
        for o in (a.result or {}).get("objections", []):
            label = OBJECTIONS.get(o.get("label"), OBJECTIONS["other"])
            obj[label] = obj.get(label, 0) + 1
    if obj:
        top = sorted(obj.items(), key=lambda x: -x[1])[:3]
        lines.append("🗣 Mijozlar e'tirozi: " + ", ".join(f"{k} ({v})" for k, v in top))

    todo = []
    if broken:
        todo.append(f"{broken} ta va'da tizimga yozilmagan yoki farq qiladi")
    if flags:
        todo.append(f"{flags} ta suhbatni tinglab tekshirish kerak (qizil bayroq)")
    if sales and agreed * 2 < len(sales):
        todo.append("suhbatlarning ko'pi aniq keyingi qadamsiz tugagan")
    if rank and rank[-1][1] < FAIR:
        todo.append(f"«{escape(rank[-1][0])}» ustida ishlash kerak")
    if avg is None:
        verdict = "sotuv suhbati baholanmadi" if sales else "bugun sotuv suhbati bo'lmadi"
    else:
        verdict = ("suhbatlar yaxshi o'tdi" if avg >= GOOD else "suhbatlar o'rtacha o'tdi" if avg >= FAIR else "suhbatlar sifati past, e'tibor kerak") + f" (o'rtacha {avg}/100)"
    lines += ["", f"<b>Xulosa:</b> {verdict}." + (" E'tibor: " + "; ".join(todo) + "." if todo else " Jiddiy muammo topilmadi."),
              "<i>Ballarni sun'iy intellekt qo'ygan. Har bir suhbat tafsiloti Bosh menejerda.</i>"]
    return "\n".join(lines)[:4000]


def _send_audio(call, chat, caption):
    with call.audio.open("rb") as f:
        data = f.read()
    ext = audio_ext(call.audio.name) or "ogg"
    name = f"suhbat_{_local(call.started_at):%Y%m%d_%H%M}.{ext}"
    if ext in VOICE_EXT:
        return tg.send_media("sendVoice", "voice", chat, name, data, caption, "audio/ogg")
    return tg.send_media("sendAudio", "audio", chat, name, data, caption, "audio/mpeg" if ext == "mp3" else "audio/mp4")


def _send_text(chat, text, reply_to=None, markup=None):
    extra = {}
    if reply_to:
        extra["reply_to_message_id"] = reply_to
    if markup:
        import json

        extra["reply_markup"] = json.dumps(markup)
    return tg.api("sendMessage", chat_id=chat, text=text, parse_mode="HTML", disable_web_page_preview="true", **extra)


def digest(day=None, now=None, send_audio=None, send_text=None, dry=False):
    """Kunlik xabar. Qaytaradi: yuborilgan tahlillar soni. `dry` — hech narsa yubormaydi va belgilamaydi (matnlar `out` ro'yxatida qaytadi)."""
    now = now or timezone.now()
    day = day or timezone.localdate(now)
    send_audio, send_text = send_audio or _send_audio, send_text or _send_text
    start = timezone.make_aware(datetime.datetime.combine(day - datetime.timedelta(days=2), datetime.time.min))
    rows = list(CallAnalysis.objects.filter(status__in=(CallAnalysis.State.DONE, CallAnalysis.State.SKIPPED), digest_at__isnull=True, call__started_at__gte=start,
                                            finished_at__lte=now).select_related("call__student", "call__lead__student", "call__parent", "call__agent")
                .order_by("call__started_at"))
    if not rows:
        return 0, []
    queued = len(analysis.pending(now, limit=100))
    for a in rows:
        verify.refresh(a, now, save=not dry)  # xodimlarga kun davomida yozib olishga vaqt berildi — hukm shu paytdagi ERP holatiga qarab
    sales = pick([a for a in rows if a.is_sales])
    problems = problems_text(rows)
    out = []
    people = recipients()
    if not people and not dry:
        log.warning("Qo'ng'iroq tahlili: botga ulangan Bosh menejer/Asoschi yo'q")
        return 0, []
    delivered = 0
    for user, chat in people or [(None, 0)]:
        if user is not None and user.role.code == RoleCode.ASOSCHI:  # asoschiga har bir yozuv emas — bitta xulosa (2026-12-26)
            text = founder_text(day, rows)
            out.append(text)
            if dry:
                continue
            try:
                send_text(chat, text)
                delivered += 1
            except Exception:  # noqa: BLE001 — bitta qabul qiluvchi xatosi boshqasiga xalaqit bermasin
                log.exception("Qo'ng'iroqlar xulosasi Asoschiga yuborilmadi")
            continue
        summary = summary_text(day, rows, queued)
        out += [summary] + ([problems] if problems else [])
        if dry:
            out += [head(a) + "\n" + detail(a) for a in sales]
            continue
        try:
            send_text(chat, summary)
            if problems:
                send_text(chat, problems)
            for a in sales:
                msg = None
                if a.call.audio:
                    try:
                        msg = send_audio(a.call, chat, head(a)).get("message_id")
                    except Exception:  # noqa: BLE001 — audio yuborilmasa ham izoh boradi
                        log.exception("Tahlil audiosi yuborilmadi: %s", a.call_id)
                text = detail(a) if msg else head(a) + "\n" + detail(a)
                send_text(chat, text[:4000], reply_to=msg)
            delivered += 1
        except Exception:  # noqa: BLE001 — bitta qabul qiluvchi xatosi boshqasiga xalaqit bermasin
            log.exception("Qo'ng'iroq tahlili yuborilmadi (chat %s)", chat)
    if dry:
        return len(rows), out
    if not delivered:
        return 0, out  # hech kimga bormadi — keyingi daqiqada qayta uriniladi
    CallAnalysis.objects.filter(pk__in=[a.pk for a in rows]).update(digest_at=now)
    return len(rows), out


# ---------------------------------------------------------------- «kim gaplashgan» tasdig'i

def agent_checks(now=None, send_audio=None, send_text=None):
    """AI eshitgan ism operatordan farq qilsa — Bosh menejerga audio va tugmalar (har qo'ng'iroq haqida bir marta). Qaytaradi: yuborilganlar soni."""
    if not settings.CALL_COACH:
        return 0
    now = now or timezone.now()
    send_audio, send_text = send_audio or _send_audio, send_text or _send_text
    people = recipients((RoleCode.BOSH_MENEJER,))
    if not people:
        return 0
    qs = (CallRecord.objects.filter(agent_check_at__isnull=True, agent_heard__gt="", started_at__gte=now - datetime.timedelta(days=3))
          .exclude(agent_source="confirmed").select_related("agent", "student", "lead__student", "parent").order_by("started_at"))
    sent = 0
    for call in qs[:5]:
        other = analysis.match_staff(call.agent_heard, call.branch_id)
        if not other or other.pk == call.agent_id:
            CallRecord.objects.filter(pk=call.pk).update(agent_check_at=now)  # mos keladi yoki xodim emas — so'ralmaydi
            continue
        if not CallRecord.objects.filter(pk=call.pk, agent_check_at__isnull=True).update(agent_check_at=now):
            continue
        op = escape(call.agent.full_name) if call.agent_id else None
        text = (f"❓ <b>Kim gaplashgan?</b>\n{_local(call.started_at):%d.%m %H:%M} · {_who(call)} · {_mmss(call.duration)}\n"
                f"Telefon operatori: <b>{op or 'belgilanmagan edi'}</b>\nSuhbatda eshitilgan ism: «{escape(call.agent_heard)}» → <b>{escape(other.full_name)}</b>\n"
                "Audioni tinglab tasdiqlang.")
        buttons = [[{"text": f"✅ {other.full_name}", "callback_data": f"cn:y:{call.pk}"}]]
        buttons.append([{"text": f"❌ {call.agent.full_name} qolsin" if op else "❌ Boshqa / noma'lum", "callback_data": f"cn:n:{call.pk}"}])
        for _user, chat in people:
            try:
                msg = None
                if call.audio:
                    msg = send_audio(call, chat, f"🎙 {_local(call.started_at):%H:%M} · {_mmss(call.duration)}").get("message_id")
                send_text(chat, text, reply_to=msg, markup={"inline_keyboard": buttons})
                sent += 1
            except Exception:  # noqa: BLE001
                log.exception("Ism tasdig'i yuborilmadi: %s", call.pk)
                CallRecord.objects.filter(pk=call.pk).update(agent_check_at=None)
    return sent


def on_callback(chat_id, data):
    """`cn:y|n:<qo'ng'iroq id>` — Bosh menejer/Admin bosadi. Qaytaradi: tugma javobi matni («✅…» bo'lsa tugmalar o'chadi)."""
    link = TelegramLink.objects.filter(chat_id=chat_id).select_related("user__role").first()
    if not link or link.user.employment_status != User.Employment.ACTIVE or link.user.role.code not in TOP:
        return "Bu amal faqat Bosh menejer uchun"
    try:
        _, action, pk = data.split(":", 2)
        call = CallRecord.objects.select_related("agent").get(pk=pk)
    except (ValueError, CallRecord.DoesNotExist):
        return "Qo'ng'iroq topilmadi"
    if call.agent_source == "confirmed":
        return "✅ Allaqachon tasdiqlangan"
    before = audit.snapshot(call)
    if action == "y":
        other = analysis.match_staff(call.agent_heard, call.branch_id)
        if not other:
            return "Xodim topilmadi"
        call.agent = other
        text = f"✅ Gaplashgan: {other.full_name}"
    else:
        text = "✅ Operator o'zgarmadi"
    call.agent_source = "confirmed"
    call.save(update_fields=["agent", "agent_source", "updated_at"])
    audit.log_update(link.user, call, before, detail="Telegram: gaplashgan xodim tasdiqlandi")
    return text
