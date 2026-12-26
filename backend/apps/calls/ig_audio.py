"""Instagram/Facebook lidlari bilan gaplashilgan qo'ng'iroq audiolari — Asoschiga (2026-11-18; 2026-11-30 gacha «Mardon aka ustoz Codialda» guruhiga borgan).

Qabul telefonidagi suhbat yozuvi ERP'ga tushgach (`attach_recording`), agar shu raqam Instagram/Facebook lidlar navbatidagi (`crm.InboxLead`)
lidniki bo'lsa va lid qo'ng'iroqdan oldin tushgan bo'lsa, bot yozuvni botga ulangan faol Asoschining shaxsiy chatiga yuboradi.
**2026-12-26 dan standart o'chiq** (buyurtmachi: har bir yozuv shart emas) — Asoschiga kunlik bitta xulosa boradi (`coach.founder_text`). Qaytarish — `IG_CALLS_AUDIO=1`.
Izohda: lid kimligi, kurs, shu lid bilan
nechanchi bog'lanish, lid tushgan sana va vaqt, qo'ng'iroq vaqti va davomiyligi. Faqat gaplashilgan (davomiyligi > 0) qo'ng'iroqlar; har yozuv bir marta.
`run_bot` har daqiqada `tick()` ni chaqiradi (yozuv Telegram'ga saytdan emas, bot jarayonidan ketadi — sayt kutib qolmaydi).
"""

import datetime
import logging
from html import escape

from django.conf import settings
from django.db.models import Exists, OuterRef
from django.utils import timezone

from apps.accounts.models import User
from apps.core.roles import RoleCode
from apps.crm.models import InboxLead
from apps.notifications import services as tg
from apps.notifications.models import TelegramLink

from .models import CallRecord
from .rec_watch import shortfall

log = logging.getLogger(__name__)
KINDS = (InboxLead.Kind.INSTAGRAM, InboxLead.Kind.FACEBOOK)
SETTLE = datetime.timedelta(seconds=60)   # yozuv yuklangach biroz kutamiz (bitta qo'ng'iroqqa ikki fayl bo'lsa — uzunrog'i qoladi)
WINDOW = datetime.timedelta(days=2)       # shu muddatda mos lid topilmasa — qaytib urinmaymiz
INCOMPLETE_WAIT = datetime.timedelta(minutes=30)  # yozuv suhbatdan qisqa: to'liq fayl kelishini suhbat tugagandan shuncha kutamiz (telefon uni qo'ng'iroq tugagach yuklaydi)
COMPLETE_GAP = 15                                 # soniya: yozuv suhbatdan shundan ko'p qisqa bo'lmasa — to'liq (kiruvchida yozuv 1–10 s keyin boshlanadi)
MIN_BYTES = 1024                          # bundan kichik fayl — ovozsiz sarlavha
VOICE_EXT = (".ogg", ".opus", ".oga")


def recipients():
    """Yozuv boradigan chatlar: botga ulangan faol Asoschi(lar)."""
    links = TelegramLink.objects.filter(chat_id__isnull=False, user__role__code=RoleCode.ASOSCHI, user__employment_status=User.Employment.ACTIVE)
    return list(links.values_list("chat_id", flat=True))


def _local(dt):
    return timezone.localtime(dt).strftime("%d.%m.%Y %H:%M")


def find_inbox(call):
    """Qo'ng'iroq raqamiga mos Instagram/Facebook lidi (qo'ng'iroqdan oldin tushgan, eng oxirgisi) yoki None."""
    if not call.phone:
        return None
    return (InboxLead.objects.filter(branch_id=call.branch_id, phone=call.phone, kind__in=KINDS, received_at__lte=call.started_at)
            .order_by("-received_at").first())


def contact_number(call, lead):
    """Lid tushgandan beri shu raqam bilan nechanchi bog'lanish (javobsiz urinishlar ham sanaladi; shu qo'ng'iroq oxirgi)."""
    return CallRecord.objects.filter(branch_id=call.branch_id, phone=call.phone, started_at__gte=lead.received_at, started_at__lte=call.started_at).count()


def caption(call, lead):
    who = escape(lead.name) if lead.name else "Ism ko'rsatilmagan"
    direction = {"Chiquvchi": "chiquvchi", "Kiruvchi": "kiruvchi"}.get(call.direction, call.direction.lower())
    lines = [
        f"🎙 <b>{lead.kind} lidi bilan suhbat</b>",
        f"👤 <b>Kim:</b> {who} · +998{lead.phone}",
        f"📚 <b>Kurs:</b> {escape(lead.course_name) if lead.course_name else '—'}",
        f"🔁 <b>Bog'lanish:</b> {contact_number(call, lead)}-marta",
        f"🆕 <b>Lid tushgan:</b> {_local(lead.received_at)}",
        f"📞 <b>Qo'ng'iroq:</b> {_local(call.started_at)} · {direction} · suhbat {call.duration // 60}:{call.duration % 60:02d}",
    ]
    rec = call.audio_duration or 0
    if rec + shortfall(call.duration) < call.duration:  # yozuv uzilgan (Shizuku/karnay): to'liq suhbat deb o'ylanmasin
        lines.append(f"⚠️ <b>Yozuv to'liq emas:</b> {rec // 60}:{rec % 60:02d} (suhbat {call.duration // 60}:{call.duration % 60:02d})")
    return "\n".join(lines)[:1024]


def _file_for(call):
    name = call.audio.name
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else "ogg"
    with call.audio.open("rb") as f:
        data = f.read()
    return f"suhbat_{call.started_at:%Y%m%d_%H%M}.{ext}", data, ext


def send(call, lead, chat):
    """Yozuvni chatga yuboradi: OGG/Opus — ovozli xabar sifatida (shu yerning o'zida tinglanadi), boshqa turlar — audio fayl."""
    filename, data, ext = _file_for(call)
    cap = caption(call, lead)
    if f".{ext}" in VOICE_EXT:
        return tg.send_media("sendVoice", "voice", chat, filename, data, cap, "audio/ogg")
    return tg.send_media("sendAudio", "audio", chat, filename, data, cap, "audio/mpeg" if ext == "mp3" else "audio/mp4")


def tick(now=None, sender=None):
    """Yuborilmagan yozuvlarni Asoschiga jo'natadi. Qaytaradi: yuborilganlar soni. Asoschi botga ulanmagan bo'lsa yozuv navbatda qoladi (2 kun)."""
    chats = recipients() if settings.IG_CALLS_AUDIO else []
    if not chats:
        return 0
    now = now or timezone.now()
    sender = sender or send
    # Faqat Instagram/Facebook lidiga tegishli yozuvlar navbatda: aks holda boshqa (lidga aloqasiz) yozuvlar oldingi 10 ta o'ringa tiqilib, hech narsa yuborilmay qolardi
    mine = InboxLead.objects.filter(branch_id=OuterRef("branch_id"), phone=OuterRef("phone"), kind__in=KINDS, received_at__lte=OuterRef("started_at"))
    qs = (CallRecord.objects.filter(audio_tg_at__isnull=True, audio_at__gte=now - WINDOW, audio_at__lte=now - SETTLE, duration__gt=0, audio_size__gte=MIN_BYTES)
          .exclude(audio="").filter(Exists(mine)).order_by("audio_at"))
    sent = 0
    for call in qs[:40]:
        if sent >= 10:
            break
        # 2026-11-24: telefon yozuv davom etayotganda oraliq nusxalarni yuklaydi; 6 daqiqalik suhbat guruhga 2 daqiqalik nusxa bo'lib ketgan edi (suhbat 1 soat bo'lsa ham shu)
        # (qo'ng'iroq tugagach qo'ng'iroq jurnali kelishi bilan eski oraliq nusxa biriktiriladi, to'liq fayl esa bir necha soniya-daqiqadan keyin).
        # Yozuv suhbatdan qisqa bo'lsa — to'liq fayl kelguncha kutamiz; kelmasa (suhbat tugagach 30 daqiqa) borini «to'liq emas» izohi bilan yuboramiz.
        ended = call.started_at + datetime.timedelta(seconds=call.duration)
        if (call.audio_duration or 0) + COMPLETE_GAP < call.duration and ended > now - INCOMPLETE_WAIT:
            continue
        lead = find_inbox(call)
        if not lead:
            continue
        # band qilib olamiz (ikkinchi jarayon qayta yubormasin); xato bo'lsa qaytaramiz
        if not CallRecord.objects.filter(pk=call.pk, audio_tg_at__isnull=True).update(audio_tg_at=now):
            continue
        delivered = 0
        for chat in chats:
            try:
                sender(call, lead, chat)
                delivered += 1
            except Exception:  # noqa: BLE001 — Telegram vaqtincha ishlamasa, keyingi daqiqada qayta uriniladi
                log.exception("Instagram lid audiosi yuborilmadi: %s", call.pk)
        if not delivered:  # hech kimga yetmadi — navbatga qaytaramiz
            CallRecord.objects.filter(pk=call.pk).update(audio_tg_at=None)
            break
        sent += 1
    return sent
