"""Telegram bot jarayoni (Docker'da `bot` xizmati): kelgan xabarlarni o'qiydi (akkaunt bog'lash) va navbatdagi xabarlarni yuboradi.

    python manage.py run_bot
"""

import json
import logging
import time

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from apps.calls import ai_notes, auto_sms, coach, ig_audio, operator, rec_watch
from apps.notifications import ig_leads, reminders, services, webapp
from apps.notifications.models import TelegramLink
from apps.tasks import daily
from apps.tasks import services as tasks
from apps.voice import services as voice

log = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Telegram bot: long polling + xabarlar navbatini yuborish"

    def handle(self, *args, **opts):
        if not settings.TELEGRAM_BOT_TOKEN:
            self.stdout.write("TELEGRAM_BOT_TOKEN berilmagan — bot kutish rejimida (deploy/set-telegram.sh bilan sozlang)")
            while not settings.TELEGRAM_BOT_TOKEN:
                time.sleep(300)
        while True:  # Telegram vaqtincha javob bermasa bot o'chib qolmasin (konteyner qayta ishga tushish siklida qolmasin)
            try:
                me = services.api("getMe")
                break
            except Exception:  # noqa: BLE001
                log.exception("getMe javob bermadi — 30 soniyadan keyin qayta uriniladi")
                time.sleep(30)
        self.stdout.write(self.style.SUCCESS(f"Bot ishga tushdi: @{me.get('username')}"))
        if webapp.enabled():  # bot menyusidagi doimiy «Davomat» tugmasi — Mini App
            try:
                services.api("setChatMenuButton", menu_button=json.dumps({"type": "web_app", "text": "Davomat", "web_app": {"url": webapp.url("attendance")}}))
            except Exception:  # noqa: BLE001
                log.exception("Menyu tugmasi o'rnatilmadi")
        self.offset, last_tick = None, 0.0
        while True:
            try:
                self.poll()
            except Exception:  # noqa: BLE001 — getUpdates ishlamasa ham eslatmalar va navbat yuborilishi davom etadi
                log.exception("getUpdates xatosi")
                time.sleep(10)
            try:
                if time.monotonic() - last_tick >= 60:  # har daqiqada: boshlangan darslar → ustozga eslatma (1–2 yengil so'rov)
                    last_tick = time.monotonic()
                    close_old_connections()
                    reminders.lesson_starts()
                    reminders.debt_before_lessons()
                    reminders.demo_before_lessons()
                    tasks.due_reminders()
                    daily.tick()  # 08:00 — bugungi reja, 18:30 — «Bugun nimalar qildingiz?»
                    reminders.lead_callbacks()
                    reminders.inbox_callbacks()
                    auto_sms.tick()  # avtomatik SMS jadvali (oy boshi, bonus, kelmagan) va muammo haqida Bosh menejerga
                    auto_sms.check_problems()
                    ig_audio.tick()  # Instagram/Facebook lidlari bilan suhbat audiolari — Asoschiga
                    rec_watch.tick()  # yozuv uzilgan/bo'sh suhbatlar haqida qabul xodimlariga (Shizuku o'chgan bo'lishi mumkin)
                    ai_notes.tick()  # suhbat yozuvidan lid izohi va qayta bog'lanish taklifi (bosh sahifada tasdiqlanadi)
                    operator.reset_daily()  # 08:00 dan keyin kechagi telefon operatori tozalanadi
                    coach.agent_checks()  # AI suhbatda boshqa ism eshitgan bo'lsa — Bosh menejerga audio va tasdiq tugmalari
                    if settings.CALL_COACH and coach.due():  # 19:00 dan keyin, kuniga bir marta; Gemini tahlili bu yerda EMAS (cron `call_coach --analyze`, bot bloklanmasin)
                        try:
                            coach.digest(day=timezone.localdate(), now=timezone.now())
                        except Exception:  # noqa: BLE001 — xulosa xatosi qolgan eslatmalarni to'xtatmasin
                            log.exception("Qo'ng'iroq tahlili xulosasi yuborilmadi")
                    ig_leads.tick()  # Instagram target lidlari jadvali (har 5 daqiqada o'zi tekshiradi)
                    services.stuck_alert()  # navbat uzoq yuborilmasa — Bosh menejerga pochta
                services.send_pending()
            except Exception:  # noqa: BLE001 — tarmoq xatosi botni to'xtatmasin
                log.exception("Bot siklida xato")
                time.sleep(10)

    def poll(self):
        """Kelgan xabarlar va tugmalarni qayta ishlaydi (long polling). `self.offset` har xabardan keyin yangilanadi (xato bo'lsa takror o'qilmaydi)."""
        params = {"timeout": 5, "allowed_updates": '["message", "callback_query"]'}
        if self.offset:
            params["offset"] = self.offset
        for upd in services.api("getUpdates", **params):
            self.offset = upd["update_id"] + 1
            if upd.get("callback_query"):  # xabardagi tugma (masalan topshiriq «✅ Bajarildi»)
                self.on_callback(upd["callback_query"])
                continue
            msg = upd.get("message") or {}
            chat = (msg.get("chat") or {}).get("id")
            if chat and msg.get("chat", {}).get("type") in ("group", "supergroup"):  # guruhga yuborish uchun chat_id ni bilish (jurnalga)
                log.warning("GURUH chat_id=%s nomi=%s", chat, (msg.get("chat") or {}).get("title"))
            if chat and msg.get("chat", {}).get("type") == "private":
                close_old_connections()
                if daily.handle_update(msg):  # kunlik reja / kechki hisobot javobi (DailyPlanMember xodimlar)
                    continue
                if voice.handle_update(msg):  # Bosh menejerning ovozli/yozma buyrug'i yoki savoli
                    continue
                if (msg.get("text") or "").strip().startswith("/instagram"):
                    services.api("sendMessage", chat_id=chat, text=ig_leads.handle_command(chat))
                    continue
                reply = services.handle_message(chat, msg.get("text", ""), (msg.get("from") or {}).get("username", ""))
                if not TelegramLink.objects.filter(chat_id=chat).exists():  # bog'lanmagan chat (masalan qo'shimcha qabul qiluvchi) — chat_id jurnalga va javobga
                    log.warning("BOT chat_id=%s username=%s", chat, (msg.get("from") or {}).get("username", ""))
                    reply += f"\n\nChat ID: {chat}"
                services.api("sendMessage", chat_id=chat, text=reply)

    def on_callback(self, cb):
        data, chat = cb.get("data") or "", (cb.get("from") or {}).get("id")
        text = "Noma'lum amal"
        if data.startswith("vc:") and chat:  # ovozli buyruq kartasi: tasdiqlash, tuzatish, bekor, variant tanlash (javobni o'zi beradi)
            close_old_connections()
            voice.on_callback(cb)
            return
        if data.startswith("td:") and chat:
            close_old_connections()
            text = tasks.done_from_telegram(chat, data[3:])
        elif data.startswith("lc:") and chat:  # lidga qayta bog'lanish: Qo'ng'iroq qilindi / +1 soat / Ertaga
            close_old_connections()
            text = services.lead_callback_from_telegram(chat, data)
        elif data.startswith("cn:") and chat:  # qo'ng'iroqda kim gaplashgani: tasdiqlash / operator qolsin
            close_old_connections()
            text = coach.on_callback(chat, data)
        elif data.startswith("ap:") and chat:  # tasdiqlash tugmalari: chegirma, naqdsiz to'lov, o'tkazma, qoldirilgan dars
            close_old_connections()
            text = services.approve_from_telegram(chat, data)
        try:
            services.api("answerCallbackQuery", callback_query_id=cb["id"], text=text)
            msg = cb.get("message") or {}
            if text.startswith("✅") and msg.get("message_id"):  # tugma qayta bosilmasin
                services.api("editMessageReplyMarkup", chat_id=msg["chat"]["id"], message_id=msg["message_id"], reply_markup=json.dumps({"inline_keyboard": []}))
        except Exception:  # noqa: BLE001
            log.exception("Callback javobi yuborilmadi")

