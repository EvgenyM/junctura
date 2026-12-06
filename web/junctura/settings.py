"""Django settings for junctura awareness platform."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# ── Security ─────────────────────────────────────────────────────────────────

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "insecure-dev-key-change-me")
DEBUG = os.environ.get("DJANGO_DEBUG", "False") == "True"
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "*").split(",")

# ── Apps ─────────────────────────────────────────────────────────────────────

INSTALLED_APPS = [
    "django_prometheus",
    "unfold",
    "unfold.contrib.filters",
    "unfold.contrib.forms",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "core",
]

# ── Admin theme (django-unfold) ─────────────────────────────────────────────

UNFOLD = {
    "SITE_TITLE": "junctura",
    "SITE_HEADER": "junctura",
    "SITE_SUBHEADER": "personal awareness platform",
    "SITE_SYMBOL": "hub",
    "SHOW_HISTORY": True,
    "SHOW_VIEW_ON_SITE": False,
    "COLORS": {
        "primary": {
            "50": "240 249 255",
            "100": "224 242 254",
            "200": "186 230 253",
            "300": "125 211 252",
            "400": "56 189 248",
            "500": "14 165 233",
            "600": "2 132 199",
            "700": "3 105 161",
            "800": "7 89 133",
            "900": "12 74 110",
            "950": "8 47 73",
        },
    },
}

MIDDLEWARE = [
    "django_prometheus.middleware.PrometheusBeforeMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_prometheus.middleware.PrometheusAfterMiddleware",
]

ROOT_URLCONF = "junctura.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "junctura.wsgi.application"

# ── Database — PostgreSQL ────────────────────────────────────────────────────

# Standard Postgres backend + django-prometheus query/connection/error
# counters exposed at /metrics. Same database (junctura-postgres), just
# instrumented — there is no separate metrics store.
POSTGRES_WITH_METRICS = "django_prometheus.db.backends.postgresql"

DATABASES = {
    "default": {
        "ENGINE": POSTGRES_WITH_METRICS,
        "NAME": os.environ.get("POSTGRES_DB", "junctura"),
        "USER": os.environ.get("POSTGRES_USER", "junctura"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
        "HOST": os.environ.get("POSTGRES_HOST", "postgres"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ── MinIO — blob storage ────────────────────────────────────────────────────

MINIO_ENDPOINT = os.environ.get("MINIO_ENDPOINT", "http://minio:9000")
MINIO_ACCESS_KEY = os.environ.get("MINIO_ROOT_USER", "")
MINIO_SECRET_KEY = os.environ.get("MINIO_ROOT_PASSWORD", "")
MINIO_BUCKET_SOURCES = os.environ.get("MINIO_BUCKET_SOURCES", "junctura-sources")
MINIO_BUCKET_AUDIO = os.environ.get("MINIO_BUCKET_AUDIO", "junctura-audio")

# ── RabbitMQ — message bus ──────────────────────────────────────────────────

BROKER = os.environ.get("BROKER", "rabbitmq")
BROKER_PORT = int(os.environ.get("BROKER_PORT", "5672"))
BROKER_VHOST = os.environ.get("BROKER_VHOST", "junctura_mq")
BROKER_USER = os.environ.get("BROKER_USER", "")
BROKER_PW = os.environ.get("BROKER_PW", "")
EXCHANGE_NAME = os.environ.get("EXCHANGE_NAME", "topic_media_processor")

# ── Worker API auth + request shaping ───────────────────────────────────────

WORKER_API_TOKEN = os.environ.get("WORKER_API_TOKEN", "")
API_BASE_URL = os.environ.get("API_BASE_URL", "http://junctura-web:8000")
JUNCTURA_DEFAULT_FORCE_REDO = (
    os.environ.get("JUNCTURA_DEFAULT_FORCE_REDO", "False") == "True"
)

# Bumped from Django's 2.5 MB default to accommodate dense multi-speaker
# transcriptions (up to ~10 MB JSONB) posted by the transcriber worker.
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

# ── Auth ────────────────────────────────────────────────────────────────────

AUTH_PASSWORD_VALIDATORS = []  # personal tool — no password complexity needed

# ── i18n ────────────────────────────────────────────────────────────────────

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Europe/Berlin"
USE_I18N = True
USE_TZ = True

# ── Static files ────────────────────────────────────────────────────────────

STATIC_URL = "/static/"
STATIC_ROOT = os.path.join(BASE_DIR, "staticfiles")
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# ── CORS ────────────────────────────────────────────────────────────────────
# FIXME(prod): lock this down before exposing the service to an untrusted
# network. Permissive policy is acceptable today only because the stack runs
# single-user on a trusted internal network. Switch to CORS_ALLOWED_ORIGINS
# with an explicit list of known frontends (or CORS_ALLOWED_ORIGIN_REGEXES)
# before external exposure.
CORS_ALLOW_ALL_ORIGINS = True

# ── Sentry / GlitchTip ─────────────────────────────────────────────────────

from glitchtip_dsn import resolve_glitchtip_dsn

if dsn := resolve_glitchtip_dsn():
    import sentry_sdk
    sentry_sdk.init(dsn=dsn, traces_sample_rate=1.0)

# ── Logging ─────────────────────────────────────────────────────────────────

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "[{asctime}] {levelname} {name}: {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO",
    },
    "loggers": {
        "junctura": {
            "handlers": ["console"],
            "level": "DEBUG" if DEBUG else "INFO",
            "propagate": False,
        },
    },
}
