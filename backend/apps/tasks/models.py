"""Topshiriqlar (buyurtmachi so'rovi 2026-10-16): xodimlar bir-biriga (yoki o'ziga) topshiriq beradi, bot eslatib turadi.
Beruvchi — `created_by`."""

from django.db import models

from apps.core.models import BaseModel


class StaffTask(BaseModel):
    class Status(models.TextChoices):
        OPEN = "Ochiq", "Ochiq"
        DONE = "Bajarildi", "Bajarildi"
        CANCELLED = "Bekor qilindi", "Bekor qilindi"
        FAILED = "Bajarilmadi", "Bajarilmadi"  # 2026-12-16: kunlik reja (botdan) — kechki hisobotda bajarilmagan deb aytilgan

    class Source(models.TextChoices):
        MANUAL = "", "Qo'lda"
        BOT = "bot", "Botdan"

    title = models.CharField("Mavzu", max_length=200)
    description = models.TextField("Izoh", blank=True)
    assignee = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="tasks_received", verbose_name="Bajaruvchi")
    due_at = models.DateTimeField("Muddat")
    status = models.CharField("Holat", max_length=16, choices=Status.choices, default=Status.OPEN)
    remind_assignee = models.BooleanField("Bajaruvchiga eslatilsin", default=True)
    remind_giver = models.BooleanField("Beruvchiga eslatilsin", default=False)
    remind_before = models.PositiveIntegerField("Muddatdan necha daqiqa oldin eslatish boshlansin", default=60)
    remind_every = models.PositiveIntegerField("Har necha daqiqada takrorlansin (0 — bir marta)", default=0)
    last_reminded_at = models.DateTimeField(null=True, blank=True)
    done_at = models.DateTimeField(null=True, blank=True)
    done_comment = models.TextField("Natija izohi", blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.TextField("Bekor qilish sababi", blank=True)
    source = models.CharField("Kategoriya", max_length=8, choices=Source.choices, default="", blank=True, db_index=True)
    plan = models.ForeignKey("DailyPlan", null=True, blank=True, on_delete=models.SET_NULL, related_name="tasks", verbose_name="Kunlik reja")

    class Meta:
        verbose_name = "Topshiriq"
        verbose_name_plural = "Topshiriqlar"
        ordering = ["due_at"]
        indexes = [models.Index(fields=["status", "due_at"]), models.Index(fields=["assignee", "status"]), models.Index(fields=["created_by", "status"])]

    def __str__(self):
        return self.title


class DailyPlanMember(BaseModel):
    """Kunlik reja so'raladigan xodim (2026-12-16, buyurtmachi so'rovi: marketolog Ergashali). Bot har kuni 8:00 da reja, 18:30 da hisobot so'raydi."""

    user = models.OneToOneField("accounts.User", on_delete=models.CASCADE, related_name="daily_plan_member", verbose_name="Xodim")
    active = models.BooleanField("Faol", default=True)

    class Meta:
        verbose_name = "Kunlik reja — xodim"
        verbose_name_plural = "Kunlik reja — xodimlar"

    def __str__(self):
        return str(self.user)


class DailyPlan(models.Model):
    """Bir xodimning bir kunlik rejasi va kechki hisoboti. Ishlar — `StaffTask` (source=bot, plan=shu)."""

    class State(models.TextChoices):
        NEW = "", "Yangi"
        ASKED = "asked", "Reja so'raldi"
        PLANNED = "planned", "Reja yozildi"
        REPORT_ASKED = "report", "Hisobot so'raldi"
        DONE = "done", "Hisobot berildi"
        MISSED = "missed", "Javob bermadi"

    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="daily_plans", verbose_name="Xodim")
    date = models.DateField("Kun", db_index=True)
    state = models.CharField("Holat", max_length=8, choices=State.choices, default="", blank=True)
    plan_text = models.TextField("Reja (xodim yozgani)", blank=True)
    report_text = models.TextField("Hisobot (xodim yozgani)", blank=True)
    asked_at = models.DateTimeField(null=True, blank=True)
    planned_at = models.DateTimeField(null=True, blank=True)
    report_asked_at = models.DateTimeField(null=True, blank=True)
    reported_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Kunlik reja"
        verbose_name_plural = "Kunlik rejalar"
        ordering = ["-date"]
        constraints = [models.UniqueConstraint(fields=["user", "date"], name="daily_plan_user_date")]

    def __str__(self):
        return f"{self.user} · {self.date:%d.%m.%Y}"
