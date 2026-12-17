"""Eski sertifikat dasturining bazasidan (`db.sqlite3`, jadval `main_certificate`) sertifikatlarni ko'chiradi — RAQAMLARI O'ZGARMAY (eski `id` = sertifikat raqami).

Sinov rejimi standart (hech narsa yozilmaydi); `--commit` bilan yoziladi. Takror ishga tushirish xavfsiz (`legacy_id = cert:<raqam>`): bor raqamlar o'tkazib yuboriladi.
Ism va kurs nomi matni o'zgartirilmaydi (qog'ozga chiqqan sertifikatdagidek). Kurs nomi ERP kursiga aniq (harf katta-kichikligi farqsiz) mos kelsa, bog'lanadi.
Talabalarga bog'lanmaydi: eski yozuvda faqat matn bor, ismi o'xshash boshqa odamga sertifikat ulanib qolmasin (botdan yuklash faqat ulanganlar uchun).
"""

import sqlite3
from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.certificates.models import Certificate
from apps.references.models import Branch, Course


class Command(BaseCommand):
    help = "Eski sertifikat dasturi bazasidan sertifikatlarni raqamlari bilan import qiladi"

    def add_arguments(self, parser):
        parser.add_argument("--file", required=True, help="Eski dasturning db.sqlite3 fayli")
        parser.add_argument("--branch", default="", help="Filial nomi (bitta faol filial bo'lsa shart emas)")
        parser.add_argument("--commit", action="store_true", help="Yozish (usiz — faqat sinov)")

    def handle(self, *args, file, branch, commit, **opts):
        b = self._branch(branch)
        try:
            con = sqlite3.connect(f"file:{file}?mode=ro", uri=True)
            rows = con.execute("select id, name, course, date, created_at from main_certificate order by id").fetchall()
        except sqlite3.Error as e:
            raise CommandError(f"Bazani o'qib bo'lmadi: {e}") from e
        courses = {c.name.lower(): c for c in Course.objects.filter(branches=b)}
        have = set(Certificate.all_objects.values_list("number", flat=True))
        old_tz = ZoneInfo("UTC")  # eski dasturda TIME_ZONE = UTC
        new, skipped, linked = [], 0, 0
        for cid, name, course_name, d, created in rows:
            if cid in have:
                skipped += 1
                continue
            course = courses.get((course_name or "").strip().lower())
            linked += bool(course)
            made = datetime.fromisoformat(created).replace(tzinfo=old_tz) if created else timezone.now()
            new.append((Certificate(number=cid, branch=b, course=course, name=(name or "").strip(), course_name=(course_name or "").strip(),
                                    date=date.fromisoformat(d), legacy_id=f"cert:{cid}"), made))
        self.stdout.write(f"Eski bazada {len(rows)} ta; yangi: {len(new)}, avval ko'chirilgan: {skipped}; kursga bog'langan: {linked}")
        if rows:
            self.stdout.write(f"Raqamlar: {rows[0][0]} … {rows[-1][0]}; keyingi sertifikat № {max(rows[-1][0], max(have, default=0)) + 1}")
        if not commit:
            self.stdout.write(self.style.WARNING("Sinov rejimi: hech narsa yozilmadi. Yozish uchun --commit"))
            return
        with transaction.atomic():
            for cert, made in new:
                cert.save()
                Certificate.all_objects.filter(pk=cert.pk).update(created_at=made)
        self.stdout.write(self.style.SUCCESS(f"Yozildi: {len(new)} ta. Keyingi raqam: {max(have | {c.number for c, _ in new}, default=0) + 1}"))

    def _branch(self, name):
        qs = Branch.objects.filter(status="Faol")
        if name:
            qs = qs.filter(name=name)
        if qs.count() != 1:
            raise CommandError("Filial aniqlanmadi: --branch bilan nomini bering")
        return qs.first()
