"""KKN — Codial kompyuter nazorati (2026-11-24, buyurtmachi so'rovi).
Notebooklardagi Windows agenti holat, batareya, joylashuv, dasturlar va hodisalarni yuboradi; Bosh menejer panelda ko'radi va
buyruq (o'chirish, aniqlash) beradi. Agent ↔ server shartnomasi: `KKN/docs/api.md` (D:\\wibecoding\\radmin\\KKN)."""

import re

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.models import BaseModel, Status

CODE_RE = re.compile(r"^C\d{1,3}$")  # notebook ustidagi yorliq: C1, C2 … (buyurtmachi qarori 2026-11-20)


def default_auto_shutdown():
    return {"enabled": False, "time": "21:30", "days": [1, 2, 3, 4, 5, 6, 7], "skip_date": None}


class Device(BaseModel):
    """Bitta notebook. Agent bir martalik ulash kodi bilan doimiy token oladi (token — faqat xeshi saqlanadi)."""

    code = models.CharField("Kod", max_length=10)
    name = models.CharField("Nomi", max_length=100, blank=True)
    branch = models.ForeignKey("references.Branch", on_delete=models.PROTECT, related_name="kkn_devices", verbose_name="Filial")
    status = models.CharField("Holat", max_length=8, choices=Status.choices, default=Status.ACTIVE)
    token_hash = models.CharField(max_length=64, blank=True, db_index=True)
    pair_code = models.CharField(max_length=8, blank=True, db_index=True)
    pair_expires_at = models.DateTimeField(null=True, blank=True)
    paired_at = models.DateTimeField("Ulangan vaqti", null=True, blank=True)
    last_seen_at = models.DateTimeField("Oxirgi aloqa", null=True, blank=True)
    agent_version = models.CharField("Agent versiyasi", max_length=20, blank=True)
    machine_id = models.CharField("Windows MachineGuid", max_length=64, blank=True)
    hostname = models.CharField(max_length=100, blank=True)
    os = models.CharField(max_length=100, blank=True)
    model_name = models.CharField("Model", max_length=100, blank=True)
    serial = models.CharField("Seriya raqami", max_length=64, blank=True)
    boot_time = models.DateTimeField("Yoqilgan vaqti", null=True, blank=True)
    software_hash = models.CharField(max_length=40, blank=True)
    # Oxirgi holat (panel ro'yxati bitta so'rovda ishlashi uchun): batareya, tizim, tarmoq, joylashuv, foydalanuvchi, faol oyna
    state = models.JSONField(default=dict, blank=True)
    state_at = models.DateTimeField(null=True, blank=True)
    at_center = models.BooleanField("Markazda", null=True, blank=True)  # None — noma'lum (wifi yo'q yoki markaz sozlanmagan)
    clock_skew_s = models.IntegerField("Soat farqi (agent − server), soniya", default=0)

    class Meta:
        verbose_name = "Kompyuter"
        verbose_name_plural = "Kompyuterlar"
        ordering = ["code"]
        constraints = [models.UniqueConstraint(fields=["code"], condition=Q(is_deleted=False), name="uniq_kkn_device_code")]

    def __str__(self):
        return self.code


class Sample(models.Model):
    """Har ~30 soniyalik holat (agent ma'lumotining tozalangan nusxasi). Saqlash muddati — `KknSettings.retention_days`."""

    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="samples")
    ts = models.DateTimeField()
    received_at = models.DateTimeField(auto_now_add=True)
    battery_percent = models.PositiveSmallIntegerField(null=True, blank=True)
    charging = models.BooleanField(null=True, blank=True)
    data = models.JSONField(default=dict)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["device", "ts"], name="uniq_kkn_sample_ts")]
        indexes = [models.Index(fields=["device", "-ts"])]

    def __str__(self):
        return f"{self.device_id} {self.ts:%Y-%m-%d %H:%M:%S}"


class AppUsage(models.Model):
    """Kun bo'yicha dasturda o'tgan **jami** soniya (agent o'sib boruvchi jami yuboradi; qayta yuborish natijani buzmaydi)."""

    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="usage")
    day = models.DateField()
    app = models.CharField(max_length=100)
    seconds = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["device", "day", "app"], name="uniq_kkn_usage")]
        indexes = [models.Index(fields=["device", "day"])]

    def __str__(self):
        return f"{self.day} {self.app} {self.seconds}s"


class Software(models.Model):
    """O'rnatilgan dastur. Ro'yxatdan yo'qolsa `removed_at` qo'yiladi (tarix saqlanadi)."""

    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="software")
    name = models.CharField(max_length=200)
    version = models.CharField(max_length=60, blank=True)
    publisher = models.CharField(max_length=120, blank=True)
    installed = models.CharField("O'rnatilgan sana (agent bergan)", max_length=20, blank=True)
    first_seen = models.DateTimeField()
    last_seen = models.DateTimeField()
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["device", "name", "version"], name="uniq_kkn_software")]

    def __str__(self):
        return f"{self.name} {self.version}".strip()


class Event(models.Model):
    """Hodisa (zaryadkadan uzilish, yoqish/o'chirish, USB, yangi dastur, himoya…). `uid` — agent UUID'i: qayta yuborish xavfsiz."""

    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="events")
    uid = models.UUIDField()
    ts = models.DateTimeField()
    type = models.CharField(max_length=32)
    data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["device", "uid"], name="uniq_kkn_event_uid")]
        indexes = [models.Index(fields=["device", "-ts"]), models.Index(fields=["type", "-ts"])]

    def __str__(self):
        return f"{self.type} {self.ts:%Y-%m-%d %H:%M:%S}"


class Command(BaseModel):
    """Menejerdan agentga buyruq. Agent keyingi `ingest` javobida oladi va `ack` bilan natijani qaytaradi."""

    class Type(models.TextChoices):
        SHUTDOWN = "shutdown", "O'chirish"
        CANCEL_SHUTDOWN = "cancel_shutdown", "O'chirishni bekor qilish"
        IDENTIFY = "identify", "Aniqlash"
        SCREENSHOT = "screenshot", "Ekran rasmi"

    class State(models.TextChoices):
        PENDING = "Navbatda", "Navbatda"
        SENT = "Yuborildi", "Yuborildi"
        DONE = "Bajarildi", "Bajarildi"
        FAILED = "Xato", "Xato"
        EXPIRED = "Eskirdi", "Eskirdi"
        CANCELLED = "Bekor qilindi", "Bekor qilindi"
        IGNORED = "E'tiborsiz", "E'tiborsiz"

    device = models.ForeignKey(Device, on_delete=models.PROTECT, related_name="commands")
    type = models.CharField(max_length=20, choices=Type.choices)
    args = models.JSONField(default=dict, blank=True)
    state = models.CharField("Holat", max_length=16, choices=State.choices, default=State.PENDING, db_index=True)
    expires_at = models.DateTimeField()
    sent_at = models.DateTimeField(null=True, blank=True)
    acked_at = models.DateTimeField(null=True, blank=True)
    detail = models.CharField(max_length=200, blank=True)

    class Meta:
        verbose_name = "Buyruq"
        verbose_name_plural = "Buyruqlar"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.device.code}: {self.get_type_display()}"


class KknSettings(models.Model):
    """Umumiy sozlamalar (bitta yozuv, pk=1). Markaz, ogohlantirish chegaralari, o'chirish jadvali, agent paroli."""

    interval_s = models.PositiveSmallIntegerField("Yuborish oralig'i (soniya)", default=30)
    screenshot_enabled = models.BooleanField("Ekran rasmi yoqilgan", default=False)
    screenshot_interval_s = models.PositiveIntegerField("Ekran rasmi oralig'i (0 — faqat so'rov bilan)", default=0)
    center_ssids = models.JSONField("Markaz Wi-Fi nomlari", default=list, blank=True)
    center_bssids = models.JSONField("Markaz router manzillari (BSSID)", default=list, blank=True)
    # «Markazda/tashqarida» faqat joylashuvdan chiqariladi: svet o'chganda hamma telefon hotspotida bo'ladi, wifi nomi tashqarida degani emas
    center_lat = models.FloatField("Markaz kengligi", null=True, blank=True)
    center_lon = models.FloatField("Markaz uzunligi", null=True, blank=True)
    center_radius_m = models.PositiveIntegerField("Markaz radiusi (metr)", default=300)
    battery_alert_percent = models.PositiveSmallIntegerField(default=15)
    offline_minutes = models.PositiveSmallIntegerField(default=5)
    outage_min_devices = models.PositiveSmallIntegerField("«Svet o'chdi»: kamida nechta kompyuter", default=3)
    retention_days = models.PositiveSmallIntegerField("Namunalarni saqlash (kun)", default=90)
    exit_password = models.JSONField("Agentdan chiqish paroli (PBKDF2 xeshi)", default=dict, blank=True)
    auto_shutdown = models.JSONField("Kunlik avtomatik o'chirish", default=default_auto_shutdown)
    latest_version = models.CharField(max_length=20, default="0.1.0")
    min_version = models.CharField(max_length=20, default="0.1.0")
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        verbose_name = "KKN sozlamalari"
        verbose_name_plural = "KKN sozlamalari"

    def __str__(self):
        return "KKN sozlamalari"

    @classmethod
    def get(cls):
        return cls.objects.get_or_create(pk=1)[0]
