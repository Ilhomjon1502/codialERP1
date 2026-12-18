"""Qo'ng'iroqlarni AI tahlil qilish va natijani yuborish (docs/user_guide/qongiroq_tahlili.md).

    python manage.py call_coach --analyze [--limit 5]      # navbatdagi yozuvlarni tahlil qiladi, so'ng suhbatdagi va'dalarni ajratadi (cron har 3 daqiqada)
    python manage.py call_coach --send [--date YYYY-MM-DD]  # kunlik xabar: Bosh menejer + Asoschi (bot 19:00 da o'zi chaqiradi)
    python manage.py call_coach --print [--date ...]        # yubormasdan matnni ko'rsatadi
    python manage.py call_coach --call <id>                 # bitta qo'ng'iroqni (qayta) tahlil qilib natijani ko'rsatadi
    python manage.py call_coach --health                    # nosozliklar: KALIT|matn qatorlari (deploy/coach_watch.sh chaqiradi)
    python manage.py call_coach --status                    # oxirgi 24 soat holati (ertasi kuni «nima bo'ldi?» uchun)
    python manage.py call_coach --verify [--date ...]       # kunning va'dalarini tizim bilan solishtirib ko'rsatadi (hech narsa yubormaydi)
"""

import datetime

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.calls import analysis, claims, coach, health, verify
from apps.calls.models import CallAnalysis, CallRecord


class Command(BaseCommand):
    help = "Qo'ng'iroqlar AI tahlili: --analyze, --send, --print, --call, --health, --status, --verify"

    def add_arguments(self, parser):
        for flag in ("--analyze", "--send", "--print", "--health", "--status", "--verify"):
            parser.add_argument(flag, action="store_true")
        parser.add_argument("--limit", type=int, default=5)
        parser.add_argument("--date", help="YYYY-MM-DD (standart: bugun)")
        parser.add_argument("--call", help="qo'ng'iroq ID (ID ning boshi ham bo'ladi)")

    def handle(self, *args, **o):
        day = datetime.date.fromisoformat(o["date"]) if o["date"] else timezone.localdate()
        if o["health"]:
            for key, text in health.findings():
                self.stdout.write(f"{key}|{text}")
            return
        if o["status"]:
            self.stdout.write("\n".join(health.status()))
            return
        if o["verify"]:
            self.verify(day)
            return
        if o["call"]:
            call = CallRecord.objects.filter(pk__startswith=o["call"]).first() if len(o["call"]) < 36 else CallRecord.objects.filter(pk=o["call"]).first()
            if not call:
                self.stderr.write("Qo'ng'iroq topilmadi")
                return
            an = analysis.analyze(call)
            self.stdout.write(f"{an.status} ball={an.score} maqsad={an.purpose} model={an.model} {an.error}")
            if an.transcript:
                self.stdout.write(an.transcript)
                claims.extract(an)
                verify.refresh(an)
            self.stdout.write(coach.detail(an))
            return
        if o["analyze"]:
            done = analysis.run(o["limit"])
            found = claims.run()
            if done or found:  # bo'sh urinishlar jurnalni to'ldirmasin (cron har 3 daqiqada)
                self.stdout.write(f"{timezone.localtime():%d.%m %H:%M} tahlil qilindi: {len(done)} (xato: {sum(1 for _, a in done if a.status == 'failed')}), va'dalar ajratildi: {found}")
        if o["send"] or o["print"]:
            n, out = coach.digest(day, dry=o["print"])
            for text in out:
                self.stdout.write(text + "\n")
            self.stdout.write(f"Yuborilgan tahlillar: {n}" if o["send"] else "Faqat ko'rsatildi (yuborilmadi)")

    def verify(self, day):
        start = timezone.make_aware(datetime.datetime.combine(day, datetime.time.min))
        end = start + datetime.timedelta(days=1)
        qs = (CallAnalysis.objects.filter(status__in=(CallAnalysis.State.DONE, CallAnalysis.State.SKIPPED), call__started_at__gte=start, call__started_at__lt=end)
              .select_related("call__student", "call__lead__student", "call__parent", "call__agent").order_by("call__started_at"))
        shown = 0
        for an in qs:
            verify.refresh(an, save=False)
            lines = coach.claim_lines(an)
            if lines:
                shown += 1
                self.stdout.write(f"{timezone.localtime(an.call.started_at):%H:%M} · {an.call.phone[-4:] if an.call.phone else '—'} · {coach._agent(an.call)}")
                self.stdout.write("\n".join(lines) + "\n")
        self.stdout.write(f"{day:%d.%m.%Y}: va'dali qo'ng'iroqlar {shown} ta (tahlillar {qs.count()} ta)")
