"""Sertifikat PDF: tayyor shablon (`template.pdf`: logotip, «SERTIFIKAT», direktor imzosi va muhri) ustiga ism, kurs, sana va raqam yoziladi.

Shablon va shriftlar git'ga kirmaydi (repo ochiq, shablonda imzo va muhr bor): ular `CERTIFICATE_ASSETS_DIR` papkasida
(standart `MEDIA_ROOT/certificate_assets/`) turadi va `certificate_assets --from <papka>` bilan o'rnatiladi. PDF saqlanmaydi — har so'rovda yasaladi.
"""

import io
from datetime import date as date_cls
from pathlib import Path

from django.conf import settings
from pypdf import PdfReader, PdfWriter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

TEMPLATE = "template.pdf"
FONTS = {"CertName": "Gilroy-ExtraBold.ttf", "CertText": "Gilroy-Medium.ttf", "CertDate": "SignikaNegative-Light.ttf"}
REQUIRED = [TEMPLATE, *FONTS.values()]
_registered = set()

LEFT = 23 * mm
MAX_WIDTH = 250 * mm  # chap chetdan o'ng chetgacha (o'ng chekka 24 mm)
APOSTROPHES = str.maketrans({"ʻ": "'", "ʼ": "'", "‘": "'", "’": "'", "`": "'", "´": "'"})


class AssetsMissing(Exception):
    """Shablon yoki shrift o'rnatilmagan."""


def assets_dir():
    return Path(getattr(settings, "CERTIFICATE_ASSETS_DIR", None) or Path(settings.MEDIA_ROOT) / "certificate_assets")


def missing_assets():
    d = assets_dir()
    return [f for f in REQUIRED if not (d / f).is_file()]


def _register_fonts():
    d = assets_dir()
    for name, file in FONTS.items():
        key = (name, str(d))
        if key not in _registered:
            pdfmetrics.registerFont(TTFont(name, str(d / file)))
            _registered.add(key)


def clean(text):
    """Shriftda bo'lmasligi mumkin bo'lgan apostrof turlarini oddiy ' ga keltiradi, ortiqcha bo'shliqlarni olib tashlaydi."""
    return " ".join(str(text or "").translate(APOSTROPHES).split())


def build(number, name, course_name, date):
    """number — None bo'lsa «№ ___» (ko'rib chiqish uchun, raqam tasdiqlanganda beriladi). Qaytaradi: PDF baytlari."""
    lost = missing_assets()
    if lost:
        raise AssetsMissing(f"Sertifikat shabloni o'rnatilmagan ({', '.join(lost)}). Administratorga ayting: `certificate_assets` buyrug'i.")
    _register_fonts()
    name, course_name = clean(name), clean(course_name)
    width, height = landscape(A4)
    packet = io.BytesIO()
    c = canvas.Canvas(packet, pagesize=(width, height))

    size = 40
    while size > 22 and stringWidth(name, "CertName", size) > MAX_WIDTH:
        size -= 1
    c.setFillColor(colors.black)
    c.setFont("CertName", size)
    c.drawString(LEFT, 103 * mm, name)

    c.setFont("CertText", 19)
    c.drawString(LEFT, 80 * mm, "Ushbu sertifikat Codial - zamonaviy kasblar akademiyasi")

    prefix, suffix = "tomonidan “ ", "  ” kursini muvaffaqiyatli"
    total = stringWidth(prefix + course_name + suffix, "CertText", 19)
    fs = 19 if total <= MAX_WIDTH else 19 * MAX_WIDTH / total  # juda uzun kurs nomi: shu qator kichrayadi
    y = 73 * mm
    x = LEFT
    c.setFont("CertText", fs)
    c.setFillColor(colors.black)
    c.drawString(x, y, prefix)
    x += stringWidth(prefix, "CertText", fs)
    c.setFillColor(colors.orange)
    c.drawString(x, y, course_name)
    x += stringWidth(course_name, "CertText", fs)
    c.setFillColor(colors.black)
    c.drawString(x, y, suffix)

    c.setFont("CertText", 19)
    c.drawString(LEFT, 66 * mm, "yakunlagani uchun taqdim etildi.")

    d = date if isinstance(date, date_cls) else date_cls.fromisoformat(str(date))
    c.setFont("CertDate", 16)
    c.drawRightString(width - 24 * mm, 31 * mm, d.strftime("%d.%m.%Y"))

    c.setFont("CertDate", 14)
    c.setFillColor(colors.grey)
    c.drawRightString(width - 25 * mm, height - 37 * mm, f"№ {number}" if number else "№ ___")
    c.save()
    packet.seek(0)

    page = PdfReader(str(assets_dir() / TEMPLATE)).pages[0]
    page.merge_page(PdfReader(packet).pages[0])
    out = PdfWriter()
    out.add_page(page)
    buf = io.BytesIO()
    out.write(buf)
    return buf.getvalue()


def filename(number, name, course_name):
    """Yuklab olinadigan fayl nomi: `Sertifikat_320_Ism_Familiya_Kurs.pdf` (faqat ASCII — Telegram va brauzerlarda xavfsiz)."""
    base = clean(f"{name} {course_name}").replace("'", "")
    safe = "".join(ch if ch.isascii() and (ch.isalnum() or ch in "-_") else "_" for ch in base.replace(" ", "_"))
    safe = "_".join(p for p in safe.split("_") if p)
    return f"Sertifikat_{number}_{safe}.pdf"[:120]
