"""Qo'ng'iroqlar (buyurtmachi so'rovi 2026-10-19): administratorlar telefonidagi (Android) qo'ng'iroqlar jurnali.
Telefondagi «Codial qo'ng'iroqlar» ilovasi har qo'ng'iroqdan keyin `POST /api/v1/calls/ingest/` ga yuboradi."""

from django.db import models

from apps.core.models import BaseModel, Status


def call_audio_path(instance, filename):
    """Suhbat yozuvi: call_audio/YYYY/MM/<qo'ng'iroq id>.<kengaytma> (asl nom saqlanmaydi — raqam yoki ism bo'lishi mumkin)."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "m4a"
    return f"call_audio/{instance.started_at:%Y/%m}/{instance.pk}.{ext}"


def recording_path(instance, filename):
    """Telefon yuborgan yozuv fayli: call_audio/rec/YYYY/MM/<yozuv id>.<kengaytma> (hech qachon o'chirilmaydi — qo'ng'iroqqa biriktirilmagan bo'lsa ham)."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "ogg"
    return f"call_audio/rec/{instance.started_at:%Y/%m}/{instance.pk}.{ext}"


class CallDevice(BaseModel):
    """Qo'ng'iroqlarni yuboradigan telefon. Ilova bir martalik ulash kodi bilan doimiy token oladi (token — faqat xeshi saqlanadi)."""

    name = models.CharField("Nomi", max_length=100)
    branch = models.ForeignKey("references.Branch", on_delete=models.PROTECT, related_name="call_devices", verbose_name="Filial")
    phone = models.CharField("SIM raqami", max_length=9, blank=True)
    status = models.CharField("Holat", max_length=8, choices=Status.choices, default=Status.ACTIVE)
    token_hash = models.CharField(max_length=64, blank=True, db_index=True)
    pair_code = models.CharField(max_length=8, blank=True, db_index=True)
    pair_expires_at = models.DateTimeField(null=True, blank=True)
    paired_at = models.DateTimeField("Ulangan vaqti", null=True, blank=True)
    last_seen_at = models.DateTimeField("Oxirgi aloqa", null=True, blank=True)
    # Telefondagi joriy operator (2026-12-17): qo'ng'iroq ekranida ko'rinadi, qo'ng'iroq jurnalga tushganda `CallRecord.agent` shundan olinadi
    operator = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="Telefondagi operator")
    operator_at = models.DateTimeField("Operator belgilangan vaqt", null=True, blank=True)
    last_card_at = models.DateTimeField("Oxirgi qo'ng'iroq kartasi", null=True, blank=True)  # kartadan keyin 10 daqiqa kirish operatorni almashtirmaydi
    app_version = models.CharField("Ilova versiyasi", max_length=20, blank=True)
    recorder_down_at = models.DateTimeField("Yozuvchi o'chgan vaqt", null=True, blank=True)  # ilova xabar beradi (Shizuku); bo'sh — ishlayapti

    class Meta:
        verbose_name = "Qo'ng'iroq qurilmasi"
        verbose_name_plural = "Qo'ng'iroq qurilmalari"
        ordering = ["name"]

    def __str__(self):
        return self.name


class CallRecord(BaseModel):
    class Direction(models.TextChoices):
        INCOMING = "Kiruvchi", "Kiruvchi"
        OUTGOING = "Chiquvchi", "Chiquvchi"
        MISSED = "Javobsiz", "Javobsiz"
        REJECTED = "Rad etilgan", "Rad etilgan"
        BLOCKED = "Bloklangan", "Bloklangan"

    device = models.ForeignKey(CallDevice, on_delete=models.PROTECT, related_name="calls", verbose_name="Qurilma")
    branch = models.ForeignKey("references.Branch", on_delete=models.PROTECT, related_name="calls")
    external_id = models.CharField("Telefondagi kalit", max_length=64)
    direction = models.CharField("Yo'nalish", max_length=12, choices=Direction.choices, db_index=True)
    number = models.CharField("Raqam (asl)", max_length=32, blank=True)
    phone = models.CharField("Raqam (9 xona)", max_length=9, blank=True, db_index=True)
    started_at = models.DateTimeField("Vaqti", db_index=True)
    duration = models.PositiveIntegerField("Suhbat (soniya)", default=0)
    contact_name = models.CharField("Telefondagi nomi", max_length=100, blank=True)
    sim = models.CharField("SIM", max_length=32, blank=True)
    is_first = models.BooleanField("Birinchi marta", default=False)
    student = models.ForeignKey("crm.Student", null=True, blank=True, on_delete=models.SET_NULL, related_name="calls")
    parent = models.ForeignKey("crm.Parent", null=True, blank=True, on_delete=models.SET_NULL, related_name="calls")
    lead = models.ForeignKey("crm.Lead", null=True, blank=True, on_delete=models.SET_NULL, related_name="calls")
    comment = models.TextField("Izoh", blank=True)
    callback_at = models.DateTimeField("Qayta qo'ng'iroq vaqti", null=True, blank=True)
    callback_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Suhbat yozuvi (2026-11-18): telefondagi yozuvchi ilova saqlagan fayl, «Codial qo'ng'iroqlar» ilovasi yuklaydi
    audio = models.FileField("Suhbat yozuvi", upload_to=call_audio_path, blank=True)
    audio_duration = models.PositiveIntegerField("Yozuv (soniya)", default=0)
    audio_size = models.PositiveIntegerField("Yozuv hajmi (bayt)", default=0)
    audio_sig = models.CharField("Yozuv imzosi", max_length=64, blank=True, db_index=True)
    audio_at = models.DateTimeField("Yozuv yuklangan vaqt", null=True, blank=True)
    audio_tg_at = models.DateTimeField("Yozuv Telegram guruhiga yuborilgan vaqt", null=True, blank=True)  # Instagram lidlari bilan suhbat (ig_audio.py)
    rec_alert_at = models.DateTimeField("Yozuv to'liq emasligi haqida xabar berilgan vaqt", null=True, blank=True)  # rec_watch.py
    # Kim gaplashgan (2026-12-17): qo'ng'iroq boshlangan paytdagi telefon operatori; AI suhbatda boshqa ism eshitsa Bosh menejer tasdiqlaydi
    agent = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="Gaplashgan xodim")
    agent_source = models.CharField("Xodim qayerdan", max_length=12, blank=True)  # operator | confirmed | manual
    agent_heard = models.CharField("Suhbatda eshitilgan ism", max_length=60, blank=True)
    agent_check_at = models.DateTimeField("Ism tekshiruvi menejerga yuborilgan vaqt", null=True, blank=True)

    class Meta:
        verbose_name = "Qo'ng'iroq"
        verbose_name_plural = "Qo'ng'iroqlar"
        ordering = ["-started_at"]
        indexes = [models.Index(fields=["branch", "started_at"]), models.Index(fields=["phone", "started_at"])]
        constraints = [models.UniqueConstraint(fields=["device", "external_id"], name="uniq_call_per_device")]

    def __str__(self):
        return f"{self.started_at:%Y-%m-%d %H:%M} {self.direction} {self.number}"

    @property
    def is_missed(self):
        return self.direction in (self.Direction.MISSED, self.Direction.REJECTED)


class SmsTemplate(BaseModel):
    """SMS qolipi (2026-10-22): administratorlar o'zi yozadi. O'rinbosarlar — `apps/calls/sms.py` PLACEHOLDERS ({talaba}, {summa}…)."""

    branch = models.ForeignKey("references.Branch", on_delete=models.PROTECT, related_name="sms_templates", verbose_name="Filial")
    name = models.CharField("Nomi", max_length=100)
    text = models.TextField("Matn")
    status = models.CharField("Holat", max_length=8, choices=Status.choices, default=Status.ACTIVE)

    class Meta:
        verbose_name = "SMS qolipi"
        verbose_name_plural = "SMS qoliplari"
        ordering = ["name"]

    def __str__(self):
        return self.name


class SmsMessage(BaseModel):
    """Qabul telefoni orqali yuboriladigan SMS. Administrator «Yuborish»ni bosadi → navbat; telefondagi ilova olib, o'z SIM'idan yuboradi
    va natijani qaytaradi. 2026-10-22 dan mijozlardan **kelgan** SMS ham (direction = Kiruvchi, status «Qabul qilindi», vaqti — sent_at,
    telefondagi kalit — external_id; faqat oddiy raqamlardan, talaba/vasiy/lidga bog'lanadi)."""

    class Direction(models.TextChoices):
        OUT = "Chiquvchi", "Chiquvchi"
        IN = "Kiruvchi", "Kiruvchi"

    class State(models.TextChoices):
        QUEUED = "Navbatda", "Navbatda"
        SENDING = "Yuborilmoqda", "Yuborilmoqda"
        SENT = "Yuborildi", "Yuborildi"
        FAILED = "Xato", "Xato"
        CANCELLED = "Bekor qilindi", "Bekor qilindi"
        RECEIVED = "Qabul qilindi", "Qabul qilindi"

    class Kind(models.TextChoices):
        DUE = "To'lov eslatmasi", "To'lov eslatmasi"
        INCOMING = "Mijozdan", "Mijozdan"
        # Avtomatik SMS (2026-10-23, auto_sms.py)
        LEAD = "Yangi lid", "Yangi lid"
        CONTRACT = "Shartnoma", "Shartnoma"
        MONTH = "Oy boshi", "Oy boshi"
        BONUS = "Oldindan to'lov", "Oldindan to'lov"
        ABSENCE = "Kelmadi", "Kelmadi"
        DEMO = "Sinov darsi", "Sinov darsi"
        BOT = "Bot taklifi", "Bot taklifi"
        INBOX = "Reklama lidi", "Reklama lidi"

    branch = models.ForeignKey("references.Branch", on_delete=models.PROTECT, related_name="sms_messages")
    direction = models.CharField("Yo'nalish", max_length=10, choices=Direction.choices, default=Direction.OUT, db_index=True)
    external_id = models.CharField("Telefondagi kalit", max_length=64, blank=True)
    student = models.ForeignKey("crm.Student", null=True, blank=True, on_delete=models.SET_NULL, related_name="sms_messages")
    parent = models.ForeignKey("crm.Parent", null=True, blank=True, on_delete=models.SET_NULL, related_name="sms_messages")
    lead = models.ForeignKey("crm.Lead", null=True, blank=True, on_delete=models.SET_NULL, related_name="sms_messages")
    device = models.ForeignKey(CallDevice, on_delete=models.PROTECT, related_name="sms_messages", verbose_name="Qurilma")
    contract = models.ForeignKey("education.Contract", null=True, blank=True, on_delete=models.SET_NULL, related_name="sms_messages")
    template = models.ForeignKey(SmsTemplate, null=True, blank=True, on_delete=models.SET_NULL, related_name="messages")
    kind = models.CharField("Turi", max_length=20, choices=Kind.choices, default=Kind.DUE)
    month = models.DateField("Oy", null=True, blank=True)
    phone = models.CharField("Raqam (9 xona)", max_length=9)
    recipient = models.CharField("Kimga", max_length=20, blank=True)  # Talaba / Talaba (2-tel) / Vasiy
    text = models.TextField("Matn")
    parts = models.PositiveSmallIntegerField("SMS soni", default=1)
    status = models.CharField("Holat", max_length=14, choices=State.choices, default=State.QUEUED, db_index=True)
    error = models.CharField("Xato", max_length=200, blank=True)
    # Qabul qiluvchiga yetib borishi (operator xabari; hamma operator yubormaydi — bo'sh = noma'lum): «Yetkazildi» | «Yetkazilmadi»
    delivery = models.CharField("Yetkazilishi", max_length=14, blank=True, db_index=True)
    delivered_at = models.DateTimeField("Yetkazilgan vaqti", null=True, blank=True)
    detail = models.CharField("Telefon ma'lumoti", max_length=200, blank=True)  # SIM, operator va operator xato kodi
    key = models.CharField("Takrorlanmaslik kaliti", max_length=140, blank=True)  # avtomatik SMS: bitta voqea + raqam = bitta SMS
    problem_alerted_at = models.DateTimeField("Muammo haqida xabar berilgan", null=True, blank=True)
    taken_at = models.DateTimeField("Telefon oldi", null=True, blank=True)
    sent_at = models.DateTimeField("Yuborildi", null=True, blank=True)

    class Meta:
        verbose_name = "SMS"
        verbose_name_plural = "SMS xabarlar"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["device", "status"]), models.Index(fields=["contract", "month"]), models.Index(fields=["branch", "created_at"]),
                   models.Index(fields=["phone", "created_at"])]
        constraints = [models.UniqueConstraint(fields=["device", "external_id"], condition=~models.Q(external_id=""), name="uniq_sms_in_per_device"),
                       models.UniqueConstraint(fields=["key"], condition=~models.Q(key=""), name="uniq_sms_auto_key")]

    def __str__(self):
        return f"{self.phone} {self.status}"


class SmsRule(BaseModel):
    """Avtomatik SMS qoidasi (2026-10-23): har filialda 5 ta; administratorlar yoqadi/o'chiradi, matn va vaqtini o'zgartiradi. Boshida o'chiq."""

    class Key(models.TextChoices):
        LEAD = "lead", "Yangi lid"
        CONTRACT = "contract", "Shartnoma tuzilganda"
        MONTH_START = "month_start", "Oy boshi: to'lov muddati"
        PREPAY_BONUS = "prepay_bonus", "Oldindan to'lov bonusi"
        ABSENCE = "absence", "Sababsiz kelmagan"
        DEMO = "demo", "Sinov darsga qatnashdi"
        BOT_REMINDER = "bot_reminder", "Botga ulanish eslatmasi"
        INBOX_LEAD = "inbox_lead", "Reklama lidi (Kompyuter savodxonligi)"
        DEMO_SIGNUP = "demo_signup", "Sinov darsga yozildi (vaqti bilan)"

    branch = models.ForeignKey("references.Branch", on_delete=models.PROTECT, related_name="sms_rules", verbose_name="Filial")
    key = models.CharField("Qoida", max_length=16, choices=Key.choices)
    enabled = models.BooleanField("Yoqilgan", default=False)
    text = models.TextField("Matn")
    send_time = models.TimeField("Yuborish vaqti", null=True, blank=True)  # jadvalli qoidalar uchun
    day = models.PositiveSmallIntegerField("Oyning kuni", null=True, blank=True)  # oy boshi (1), bonus (25)
    enabled_at = models.DateTimeField("Yoqilgan vaqti", null=True, blank=True)  # shundan oldingi voqealarga SMS ketmaydi
    last_run_on = models.DateField("Oxirgi ishga tushgan kun", null=True, blank=True)

    class Meta:
        verbose_name = "Avtomatik SMS qoidasi"
        verbose_name_plural = "Avtomatik SMS qoidalari"
        ordering = ["branch", "key"]
        constraints = [models.UniqueConstraint(fields=["branch", "key"], condition=models.Q(is_deleted=False), name="uniq_sms_rule")]

    def __str__(self):
        return f"{self.get_key_display()} ({self.branch})"


class CallSuggestion(BaseModel):
    """Suhbatdan keyin AI taklifi (2026-12-18): suhbat yozuvidan lid izohi, holati va qayta bog'lanish vaqti. Hech narsa o'zi yozilmaydi —
    administrator bosh sahifada tahrirlab tasdiqlaydi (`ai_notes.apply`) yoki rad etadi."""

    class State(models.TextChoices):
        PENDING = "Kutilmoqda", "Kutilmoqda"
        APPLIED = "Tasdiqlandi", "Tasdiqlandi"
        DISMISSED = "Rad etildi", "Rad etildi"
        SKIPPED = "Kerak emas", "Kerak emas"  # suhbat bo'lmagan / yozuv bo'sh / lid o'chirilgan
        ERROR = "Xato", "Xato"

    call = models.OneToOneField(CallRecord, on_delete=models.CASCADE, related_name="suggestion", verbose_name="Qo'ng'iroq")
    branch = models.ForeignKey("references.Branch", on_delete=models.PROTECT, related_name="call_suggestions")
    lead = models.ForeignKey("crm.Lead", null=True, blank=True, on_delete=models.SET_NULL, related_name="call_suggestions")
    state = models.CharField("Holat", max_length=12, choices=State.choices, default=State.PENDING, db_index=True)
    comment = models.TextField("Taklif qilingan izoh", blank=True)
    status = models.CharField("Taklif qilingan lid holati", max_length=1, blank=True)
    callback_at = models.DateTimeField("Taklif qilingan qayta bog'lanish vaqti", null=True, blank=True)
    note = models.CharField("AI izohi (nima uchun)", max_length=300, blank=True)  # suhbatdan dalil: «ertaga soat 10 da qo'ng'iroq qiling dedi»
    model = models.CharField(max_length=60, blank=True)
    ms = models.PositiveIntegerField(default=0)
    tries = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=300, blank=True)
    # tasdiqlangandagi qiymatlar (taklif bilan solishtirish — statistika: tahrirsiz tasdiqlanganlar)
    applied_comment = models.TextField(blank=True)
    applied_status = models.CharField(max_length=1, blank=True)
    applied_callback_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Qo'ng'iroqdan keyingi AI taklifi"
        verbose_name_plural = "Qo'ng'iroqdan keyingi AI takliflari"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["branch", "state"])]

    def __str__(self):
        return f"{self.call_id} {self.state}"


class CallRecording(BaseModel):
    """Telefon yuborgan HAR BIR suhbat yozuvi (2026-11-19): qo'ng'iroqqa biriktirilgan bo'lsa ham, biriktirilmagan bo'lsa ham saqlanadi va
    «Qo'ng'iroqlar → Yozuvlar» ro'yxatida ko'rinadi. Mos qo'ng'iroq jurnalga keyinroq kelsa, o'zi biriktiriladi (`services.rematch_recordings`)."""

    device = models.ForeignKey(CallDevice, on_delete=models.PROTECT, related_name="recordings", verbose_name="Qurilma")
    branch = models.ForeignKey("references.Branch", on_delete=models.PROTECT, related_name="call_recordings")
    file = models.FileField("Yozuv fayli", upload_to=recording_path, blank=True)
    filename = models.CharField("Telefondagi fayl nomi", max_length=200, blank=True)
    number = models.CharField("Raqam (9 xona)", max_length=9, blank=True, db_index=True)
    direction = models.CharField("Yo'nalish (fayl nomidan)", max_length=12, blank=True)
    started_at = models.DateTimeField("Yozuv boshlangan", db_index=True)
    ended_at = models.DateTimeField("Fayl o'zgargan vaqt", null=True, blank=True)
    duration = models.PositiveIntegerField("Davomiyligi (soniya)", default=0)
    size = models.PositiveIntegerField("Hajmi (bayt)", default=0)
    sig = models.CharField("Imzo", max_length=64, blank=True, db_index=True)
    call = models.ForeignKey(CallRecord, null=True, blank=True, on_delete=models.SET_NULL, related_name="recordings", verbose_name="Qo'ng'iroq")

    class Meta:
        verbose_name = "Suhbat yozuvi"
        verbose_name_plural = "Suhbat yozuvlari"
        ordering = ["-started_at"]
        constraints = [models.UniqueConstraint(fields=["device", "sig"], condition=~models.Q(sig=""), name="uniq_recording_sig_per_device")]

    def __str__(self):
        return f"{self.started_at:%Y-%m-%d %H:%M} {self.number or '—'} {self.duration}s"


class OperatorLog(BaseModel):
    """Telefon operatori tarixi (2026-12-17): qo'ng'iroq jurnalga kech tushsa ham, boshlangan paytdagi operator topiladi. user bo'sh — operator tozalangan."""

    class Source(models.TextChoices):
        LOGIN = "login", "ERP'ga kirdi"
        ERP = "erp", "ERP tugmasi"
        PHONE = "phone", "Telefondan tanlandi"
        RESET = "reset", "Kun boshida tozalandi"

    device = models.ForeignKey(CallDevice, on_delete=models.CASCADE, related_name="operator_log")
    user = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    at = models.DateTimeField(db_index=True)
    source = models.CharField(max_length=8, choices=Source.choices)

    class Meta:
        verbose_name = "Operator tarixi"
        verbose_name_plural = "Operator tarixi"
        ordering = ["-at"]
        indexes = [models.Index(fields=["device", "at"])]

    def __str__(self):
        return f"{self.at:%d.%m %H:%M} {self.user_id or '—'}"


class CallAnalysis(BaseModel):
    """Qo'ng'iroqning AI tahlili (2026-12-17): maqsad (sotuv/yo'q), transkript va 100 ballik rubrika (docs/sales_ai/04). Bir qo'ng'iroq + bir rubrika versiyasi = bitta yozuv.
    Ball modeldan emas, server hisobidan (`analysis.rescore`). Hozircha natija faqat Bosh menejer va Asoschiga (19:00)."""

    class State(models.TextChoices):
        QUEUED = "queued", "Navbatda"
        PROCESSING = "processing", "Tahlil qilinmoqda"
        DONE = "done", "Tayyor"
        SKIPPED = "skipped", "Sotuv emas / o'tkazildi"
        FAILED = "failed", "Xato"

    call = models.ForeignKey(CallRecord, on_delete=models.CASCADE, related_name="analyses")
    status = models.CharField(max_length=10, choices=State.choices, default=State.QUEUED, db_index=True)
    purpose = models.CharField("Maqsad", max_length=20, blank=True)
    is_sales = models.BooleanField("Sotuv qo'ng'irog'i", default=False)
    score = models.PositiveSmallIntegerField("Ball (100 dan)", null=True, blank=True)
    coverage = models.CharField("Qamrov", max_length=10, blank=True)  # full | partial
    transcript = models.TextField("Transkript", blank=True)
    result = models.JSONField("Natija", default=dict, blank=True)
    provider = models.CharField(max_length=20, blank=True)
    model = models.CharField(max_length=60, blank=True)
    prompt_version = models.CharField(max_length=10, blank=True)
    rubric_version = models.CharField(max_length=10)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    error = models.CharField(max_length=300, blank=True)
    digest_at = models.DateTimeField("19:00 xabarga kiritilgan vaqt", null=True, blank=True)

    class Meta:
        verbose_name = "Qo'ng'iroq tahlili"
        verbose_name_plural = "Qo'ng'iroq tahlillari"
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["call", "rubric_version"], name="uniq_analysis_per_rubric")]
        indexes = [models.Index(fields=["status", "created_at"])]

    def __str__(self):
        return f"{self.call_id} {self.status} {self.score if self.score is not None else '—'}"
