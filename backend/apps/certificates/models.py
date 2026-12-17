"""Sertifikatlar (buyurtmachi so'rovi 2026-12-17). Eski «sertifikat» dasturidagi (Django, `main_certificate`) raqamlash davom etadi:
sertifikat raqami — yagona ketma-ket son (1–319 eski dasturdan import qilingan, yangilari 320 dan). Berilgan sertifikatdagi ism va kurs nomi
sertifikatning o'z nusxasi sifatida saqlanadi: keyin talaba kartochkasi o'zgarsa ham chiqarilgan sertifikat o'zgarmaydi."""

from django.db import models

from apps.core.models import BaseModel


class Certificate(BaseModel):
    class Source(models.TextChoices):
        STAFF = "", "Xodim"
        BOT = "bot", "Botdan"  # o'quvchi testdan o'tib, ismini botda tasdiqlagach avtomatik berilgan

    number = models.PositiveIntegerField("Raqami", unique=True)  # o'chirilganlarni ham o'z ichiga oladi — raqam qayta berilmaydi
    branch = models.ForeignKey("references.Branch", on_delete=models.PROTECT, related_name="certificates")
    student = models.ForeignKey("crm.Student", null=True, blank=True, on_delete=models.SET_NULL, related_name="certificates", verbose_name="Talaba")
    contract = models.ForeignKey("education.Contract", null=True, blank=True, on_delete=models.SET_NULL, related_name="certificates", verbose_name="Shartnoma")
    course = models.ForeignKey("references.Course", null=True, blank=True, on_delete=models.SET_NULL, related_name="certificates", verbose_name="Kurs")
    name = models.CharField("Ism familiya (sertifikatda)", max_length=120)
    course_name = models.CharField("Kurs nomi (sertifikatda)", max_length=120)
    date = models.DateField("Sana (sertifikatda)")
    source = models.CharField("Qanday berilgan", max_length=8, choices=Source.choices, default="", blank=True)

    class Meta:
        verbose_name = "Sertifikat"
        verbose_name_plural = "Sertifikatlar"
        ordering = ["-number"]
        indexes = [models.Index(fields=["branch", "date"]), models.Index(fields=["student"])]

    def __str__(self):
        return f"№{self.number} {self.name}"
