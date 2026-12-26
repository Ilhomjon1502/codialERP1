"""Umumiy sozlamalar. Muhitga xos qiymatlar .env / muhit o'zgaruvchilaridan olinadi."""

import os
from pathlib import Path
from urllib.parse import unquote, urlparse

BASE_DIR = Path(__file__).resolve().parent.parent.parent  # backend/
REPO_DIR = BASE_DIR.parent
FRONTEND_DIR = Path(os.environ.get("FRONTEND_DIR", REPO_DIR / "frontend"))


def env(name, default=None):
    return os.environ.get(name, default)


def env_bool(name, default=False):
    return str(env(name, default)).lower() in ("1", "true", "yes", "on")


def env_list(name, default=""):
    return [x.strip() for x in str(env(name, default)).split(",") if x.strip()]


def parse_database_url(url):
    """postgres://user:pass@host:5432/name yoki sqlite:///path/to/db.sqlite3"""
    u = urlparse(url)
    if u.scheme == "sqlite":
        path = unquote(u.path)
        if path.startswith("/") and len(path) > 2 and path[2] == ":":  # Windows: /D:/...
            path = path[1:]
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": path or BASE_DIR / "db.sqlite3"}
    if u.scheme in ("postgres", "postgresql"):
        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": u.path.lstrip("/"),
            "USER": unquote(u.username or ""),
            "PASSWORD": unquote(u.password or ""),
            "HOST": u.hostname or "",
            "PORT": str(u.port or ""),
            "CONN_MAX_AGE": 60,
        }
    raise ValueError(f"Qo'llab-quvvatlanmaydigan DATABASE_URL: {u.scheme}")


SECRET_KEY = env("SECRET_KEY", "")
DEBUG = False
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS", "")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "apps.core",
    "apps.accounts",
    "apps.references",
    "apps.finance",
    "apps.crm",
    "apps.education",
    "apps.payroll",
    "apps.notifications",
    "apps.ai_assistant",
    "apps.importer",
    "apps.tasks",
    "apps.calls",
    "apps.kkn",
    "apps.clientbot",
    "apps.voice",
    "apps.reports",
    "apps.certificates",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES = {"default": parse_database_url(env("DATABASE_URL", f"sqlite:///{BASE_DIR / 'db.sqlite3'}"))}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "accounts.User"

# Parol siyosati (2026-11-19, tashqi pentestdan keyin; 2026-10-13 dagi «faqat 4 belgi» qarori almashtirildi, docs/decisions.md):
# kamida 8 belgi, faqat raqamdan iborat bo'lmasin, keng tarqalgan parol (1234, password…) bo'lmasin.
# Qoida faqat YANGI parol qo'yilganda qo'llanadi — mavjud parollar bilan kirish o'zgarmaydi.
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
PASSWORD_RESET_TIMEOUT = 60 * 60 * 24  # parol o'rnatish havolasi 24 soat amal qiladi (2026-11-19: 72 soatdan qisqartirildi)

LANGUAGE_CODE = "uz"
TIME_ZONE = "Asia/Tashkent"

# Kelmagan talabalar bilan bog'lanish (bosh sahifa, 08:30 reja) shu sanadan boshlab hisoblanadi; eskilari faqat Davomatlar → Kelmaganlar sahifasida (2026-11-09, buyurtmachi qarori)
ABSENT_CONTACT_FROM = "2026-11-09"

# Statistika «Yo'nalish»: boshlang'ich kurs guruhlari shu raqamdan boshlab hisoblanadi (Kompyuter savodxonligi #194 dan; 2026-11-09)
COURSE_PATHS_FROM_GROUP = 194
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = Path(env("STATIC_ROOT", BASE_DIR / "staticfiles"))
MEDIA_URL = "/media/"
MEDIA_ROOT = Path(env("MEDIA_ROOT", BASE_DIR / "media"))
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# Front-end bir domendan beriladi: sessiya + CSRF, CORS kerak emas
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 60 * 60 * 24 * 14
CSRF_COOKIE_HTTPONLY = False  # front-end CSRF tokenni cookie'dan o'qiydi
CSRF_COOKIE_SAMESITE = "Lax"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PAGINATION_CLASS": "apps.core.pagination.Pagination",
    "PAGE_SIZE": 50,
    "COERCE_DECIMAL_TO_STRING": False,
    "EXCEPTION_HANDLER": "apps.core.exceptions.exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_RATES": {"login": env("LOGIN_RATE", "10/min"), "password": "5/min"},
    # Nginx bitta proksi: mijoz manzili — X-Forwarded-For ning OXIRGI qiymati (Nginx qo'shgani). Aks holda mijoz
    # sarlavhani o'zi yozib, urinishlar cheklovini cheksiz aylanib o'tadi (2026-11-02 da serverda isbotlangan).
    "NUM_PROXIES": 1,
}
SPECTACULAR_SETTINGS = {"TITLE": "Codial ERP API", "VERSION": "1.0", "SERVE_INCLUDE_SCHEMA": False}

# Parol o'rnatish havolasi shu manzilga yuboriladi
FRONTEND_URL = env("FRONTEND_URL", "http://localhost:8000")

EMAIL_BACKEND = env("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = env("EMAIL_HOST", "")
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "Codial ERP <noreply@localhost>")

# Telegram bot (CLAUDE.md 12). Token — deploy/set-telegram.sh bilan .env ga
TELEGRAM_BOT_TOKEN = env("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_BOT_USERNAME = env("TELEGRAM_BOT_USERNAME", "")
TELEGRAM_ATTENDANCE_DELAY_MIN = int(env("TELEGRAM_ATTENDANCE_DELAY_MIN", "30"))

# Mijozlar boti (o'quvchi va vasiylar, 2026-10-24): alohida bot. Token — deploy/set-clientbot.sh bilan .env ga
CLIENT_BOT_TOKEN = env("CLIENT_BOT_TOKEN", "")
CLIENT_BOT_USERNAME = env("CLIENT_BOT_USERNAME", "")

# AI yordamchi (M9, CLAUDE.md 13). Kalit faqat deploy/.env da: serverda `bash deploy/set-ai.sh`
AI_PROVIDER = env("AI_PROVIDER", "gemini")  # gemini | anthropic | openai
AI_API_KEY = env("AI_API_KEY", "")
AI_MODEL = env("AI_MODEL", "")  # bo'sh — provayder standarti (providers.DEFAULT_MODELS)
AI_DAILY_LIMIT = int(env("AI_DAILY_LIMIT", "50"))  # bir xodimga kuniga LLM so'rovlari
AI_MAX_ROWS = int(env("AI_MAX_ROWS", "500"))
AI_SQL_TIMEOUT_S = float(env("AI_SQL_TIMEOUT_S", "5"))
AI_HTTP_TIMEOUT_S = float(env("AI_HTTP_TIMEOUT_S", "20"))  # bitta model javobi
AI_TOTAL_TIMEOUT_S = float(env("AI_TOTAL_TIMEOUT_S", "40"))  # zaxira modellar bilan birga (gunicorn timeout 60 s)
AI_MODEL_FALLBACKS = env_list("AI_MODEL_FALLBACKS") if env("AI_MODEL_FALLBACKS") is not None else None  # None — provayder standarti
AI_MODEL_STRONG = env_list("AI_MODEL_STRONG")  # bo'sh — provayder standarti (SQL xato bo'lsa qayta so'rash uchun)
# Google Sheets hisobot (Foyda → «Hisobot olish»): kalit va fayl ID'si deploy/set-google.sh bilan
GOOGLE_SERVICE_ACCOUNT_B64 = env("GOOGLE_SERVICE_ACCOUNT_B64", "")  # service account JSON, base64
GOOGLE_SHEET_ID = env("GOOGLE_SHEET_ID", "")
LEAD_REPORT_SHEET_ID = env("LEAD_REPORT_SHEET_ID", "")  # Instagram/Facebook lidlarining kunlik hisoboti (Lid_hisoboti_shablon), har kuni yangi varaq
LEAD_REPORT_TEMPLATE_TAB = env("LEAD_REPORT_TEMPLATE_TAB", "Lid hisoboti")  # shu varaq nusxalanadi
IG_LEADS_CHAT_ID = int(env("IG_LEADS_CHAT_ID", "-1001530659909") or 0)  # Codial (ichki guruh): Instagram lidlari shu yerga
IG_CALLS_AUDIO = env("IG_CALLS_AUDIO", "0") == "1"  # Instagram/Facebook suhbat audiolari Asoschiga bittalab; 2026-12-26 dan o'chiq — kunlik bitta xulosa (coach.founder_text)
AI_CALL_NOTES = env("AI_CALL_NOTES", "1") != "0"  # suhbat tahlilidan lid izohi/vaqti taklifi (apps/calls/ai_notes.py; Gemini'ni o'zi chaqirmaydi, CALL_COACH kerak; 0 — o'chiq)
IG_REPORT_CHAT_ID = int(env("IG_REPORT_CHAT_ID", "-1004452073346") or 0)  # Instagram/Facebook lidlari kunlik hisoboti (19:00, qisqa matn) shu guruhga ham boradi (0 — o'chiq)
IG_LEADS_SHEET_URL = env("IG_LEADS_SHEET_URL", "")  # Instagram target lidlari jadvali (havola — maxfiy, faqat deploy/.env da)
# Meta (Instagram/Facebook) API: token faqat deploy/set-meta.sh orqali deploy/.env ga yoziladi
META_ACCESS_TOKEN = env("META_ACCESS_TOKEN", "")
META_APP_ID = env("META_APP_ID", "")  # ixtiyoriy: token muddati va ruxsatlarini tekshirish uchun (debug_token)
META_APP_SECRET = env("META_APP_SECRET", "")
META_GRAPH_VERSION = env("META_GRAPH_VERSION", "v23.0")
SITE_SYNC_URL = env("SITE_SYNC_URL", "")  # sayt manzili (https://www.codialinfo.uz/api/erp/lead-status): sayt arizasi holati shu yerga yuboriladi
SITE_SYNC_KEY = env("SITE_SYNC_KEY", "")  # HMAC imzo kaliti (saytdagi ERP_SYNC_KEY bilan bir xil), deploy/.env
INBOX_SITE_KEY = env("INBOX_SITE_KEY", "")  # saytdagi forma serveri shu kalit bilan lidni ERP navbatiga yuboradi (deploy/.env)
# Foyda taqsimoti: (hisobotdagi nom, kreditor nomida qatnashadigan so'z, foiz)
PROFIT_SHARE_HOLDERS = [("MNSH", "mnsh", 75), ("Ilhomjon", "ilhomjon", 25)]
AI_THINKING = env("AI_THINKING", "low")  # Gemini thinkingLevel: low | high; bo'sh — model standarti

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
}

# API hujjati (/api/docs/) ba'zi APIView'larni avtomatik tasvirlay olmaydi — faqat hujjatga ta'sir qiladi
SILENCED_SYSTEM_CHECKS = ["drf_spectacular.W001", "drf_spectacular.W002"]

# Call coaching (Codex 2026-12-17)
CALL_COACH = env("CALL_COACH", "1") != "0"
CALL_COACH_MODEL = env("CALL_COACH_MODEL", "gemini-3.7-flash")
CALL_COACH_MIN_SECONDS = int(env("CALL_COACH_MIN_SECONDS", "30"))
