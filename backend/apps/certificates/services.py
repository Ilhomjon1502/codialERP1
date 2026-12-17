"""Sertifikat berish: raqam berish, takror tekshiruvi, talaba ismini to'g'rilash. Biznes mantiq shu yerda (view faqat chaqiradi)."""

import datetime

from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.core import audit
from apps.core.permissions import can
from apps.core.scoping import in_scope
from apps.crm.services import find_duplicate, validate_name

from . import pdf
from .models import Certificate

NAME_MAX = 120
COURSE_MAX = 120
MAX_ITEMS = 60  # bir marta berish mumkin bo'lgan sertifikatlar (guruh sig'imidan ancha katta)


class Duplicates(Exception):
    """Talabaga shu kurs bo'yicha sertifikat avval berilgan — `force` bilan tasdiqlansa beriladi."""

    def __init__(self, rows):
        super().__init__("Sertifikat avval berilgan")
        self.rows = rows  # [{"index", "name", "number", "date"}]


def next_number():
    """Keyingi raqam: o'chirilganlarni ham hisobga olgan eng katta raqam + 1 (raqam qayta berilmaydi)."""
    return (Certificate.all_objects.aggregate(m=Max("number"))["m"] or 0) + 1


def default_name(student):
    return f"{student.first_name} {student.last_name}".strip()


def student_certificates(student, course_name):
    """Talabaning shu kurs nomi bilan oldin berilgan sertifikatlari (harf katta-kichikligi farqsiz). Kurs nomi tahrirlanishi mumkin,
    shuning uchun shartnomadagi kursga emas, sertifikatda yoziladigan nomga qaraladi."""
    return Certificate.objects.filter(student=student, course_name__iexact=pdf.clean(course_name))


def _clean_item(item, index):
    name, course_name = pdf.clean(item.get("name")), pdf.clean(item.get("course_name"))
    errors = {}
    if not 3 <= len(name) <= NAME_MAX:
        errors["name"] = f"Ism familiya kamida 3, ko'pi bilan {NAME_MAX} belgi bo'lsin"
    if not 2 <= len(course_name) <= COURSE_MAX:
        errors["course_name"] = f"Kurs nomi kamida 2, ko'pi bilan {COURSE_MAX} belgi bo'lsin"
    date = item.get("date")
    if not isinstance(date, datetime.date):
        errors["date"] = "Sanani kiriting"
    if errors:
        raise ValidationError({"items": {index: errors}})
    return name, course_name, date


def rename_student(user, student, name):
    """Talaba kartochkasidagi ism va familiyani sertifikatdagi nomga o'zgartiradi (birinchi so'z — ism, qolgani — familiya; sharif tegilmaydi)."""
    parts = name.split()
    if len(parts) < 2:
        raise ValidationError({"name": "Talaba kartochkasini yangilash uchun ism va familiyani yozing"})
    first, last = validate_name(parts[0], "name"), validate_name(" ".join(parts[1:]), "name")
    if (first, last) == (student.first_name, student.last_name):
        return
    if find_duplicate(student.branch, first, last, [student.phone1, student.phone2], exclude_pk=student.pk):
        raise ValidationError({"name": "Shu ism bilan boshqa talaba bor (telefoni bir xil). Avval talabalar ro'yxatini tekshiring"})
    before = audit.snapshot(student)
    student.first_name, student.last_name, student.updated_by = first, last, user
    student.save()
    audit.log_update(user, student, before, detail="Sertifikat berishda ism to'g'rilandi")


def issue(user, items, branch=None):
    """items: [{contract, student?, name, course_name, date, force, rename_student}] → [Certificate]. Hammasi bir tranzaksiyada, raqamlar ketma-ket.

    `contract` berilsa talaba, kurs va filial shartnomadan olinadi; bo'lmasa (ERPdan oldin o'qiganlar) `branch` majburiy."""
    if not items:
        raise ValidationError({"items": "Hech narsa tanlanmagan"})
    if len(items) > MAX_ITEMS:
        raise ValidationError({"items": f"Bir martada ko'pi bilan {MAX_ITEMS} ta sertifikat berish mumkin"})
    prepared, dups = [], []
    for i, item in enumerate(items):
        name, course_name, date = _clean_item(item, i)
        contract = item.get("contract")
        student, course = (contract.student, contract.course) if contract else (None, None)
        b = contract.branch if contract else branch
        if b is None:
            raise ValidationError({"branch": "Filialni tanlang"})
        if not in_scope(user, b.pk):
            raise ValidationError({"items": {i: {"contract": "Bu filial sizning doirangizda emas"}}})
        if item.get("rename_student") and student and not can(user, "contracts", "e"):
            raise ValidationError({"items": {i: {"rename_student": "Talaba ma'lumotini o'zgartirishga ruxsatingiz yo'q"}}})
        if student and not item.get("force"):
            old = student_certificates(student, course_name).order_by("-number").first()  # eng oxirgisi
            if old:
                dups.append({"index": i, "name": name, "number": old.number, "date": old.date.isoformat(), "old_name": old.name, "old_course": old.course_name,
                             "source": old.source})
        prepared.append((b, student, contract, course, name, course_name, date, bool(item.get("rename_student"))))
    if dups:
        raise Duplicates(dups)

    created = []
    with transaction.atomic():
        for b, student, contract, course, name, course_name, date, rename in prepared:
            if rename and student:
                rename_student(user, student, name)
            created.append(_create(user, b, student, contract, course, name, course_name, date))
    return created


def _create(user, branch, student, contract, course, name, course_name, date, tries=5, source="", detail="Sertifikat berildi"):
    for attempt in range(tries):
        try:
            with transaction.atomic():
                cert = Certificate.objects.create(number=next_number(), branch=branch, student=student, contract=contract, course=course, name=name,
                                                  course_name=course_name, date=date, source=source, created_by=user, updated_by=user)
            audit.log_create(user, cert, detail=detail)
            return cert
        except IntegrityError:  # ikki administrator bir vaqtda — raqam band bo'lib qoldi, keyingisini olamiz
            if attempt == tries - 1:
                raise
    raise RuntimeError("unreachable")


def issue_for_bot(student, contract, course, name, date=None):
    """Mijozlar botidan: o'quvchi testdan o'tib, ismini botda tasdiqlagach sertifikat AVTOMATIK beriladi (xodim ishtirokisiz).
    Qaytaradi: (sertifikat, yangi_berildimi). Shu kurs bo'yicha sertifikat bor bo'lsa — yangisi berilmaydi, borini qaytaradi (tugmani ikki marta bosish himoyasi)."""
    old = student_certificates(student, course.name).order_by("-number").first()
    if old:
        return old, False
    lost = pdf.missing_assets()
    if lost:
        raise pdf.AssetsMissing(f"Sertifikat shabloni o'rnatilmagan ({', '.join(lost)})")
    name = pdf.clean(name)
    if not 3 <= len(name) <= NAME_MAX:
        raise ValidationError({"name": f"Ism familiya kamida 3, ko'pi bilan {NAME_MAX} belgi bo'lsin"})
    branch = contract.branch if contract else student.branch
    cert = _create(None, branch, student, contract, course, name, course.name, date or timezone.localdate(), source=Certificate.Source.BOT,
                   detail="Sertifikat testdan o'tgach, botda tasdiqlangan ism bilan avtomatik berildi")
    return cert, True


def pdf_bytes(cert):
    return pdf.build(cert.number, cert.name, cert.course_name, cert.date)


def pdf_name(cert):
    return pdf.filename(cert.number, cert.name, cert.course_name)
