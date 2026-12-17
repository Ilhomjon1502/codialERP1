"""Sertifikat shabloni va shriftlarini o'rnatadi (git'ga kirmaydi: shablonda direktor imzosi va muhri bor, repo ochiq).

  python manage.py certificate_assets --from <papka>   # papkada: template.pdf, Gilroy-ExtraBold.ttf, Gilroy-Medium.ttf, SignikaNegative-Light.ttf
  python manage.py certificate_assets                  # faqat holatni ko'rsatadi
Serverda papka `media` hajmida turadi (`/app/media/certificate_assets`), shuning uchun qayta qurishda yo'qolmaydi."""

import shutil

from django.core.management.base import BaseCommand, CommandError

from apps.certificates import pdf


class Command(BaseCommand):
    help = "Sertifikat shabloni va shriftlarini o'rnatadi yoki holatini ko'rsatadi"

    def add_arguments(self, parser):
        parser.add_argument("--from", dest="src", default="", help="Fayllar turgan papka")

    def handle(self, *args, src, **opts):
        dst = pdf.assets_dir()
        if src:
            from pathlib import Path

            s = Path(src)
            lost = [f for f in pdf.REQUIRED if not (s / f).is_file()]
            if lost:
                raise CommandError(f"{s} papkada yo'q: {', '.join(lost)}")
            dst.mkdir(parents=True, exist_ok=True)
            for f in pdf.REQUIRED:
                shutil.copyfile(s / f, dst / f)
            self.stdout.write(self.style.SUCCESS(f"O'rnatildi: {dst}"))
        lost = pdf.missing_assets()
        self.stdout.write(f"Papka: {dst}")
        self.stdout.write(self.style.ERROR(f"Yetishmaydi: {', '.join(lost)}") if lost else self.style.SUCCESS("Hammasi joyida"))
