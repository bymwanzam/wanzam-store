"""Wanzam store settings. Values that differ per machine come from .env (see .env.example)."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-insecure-key-change-me")
DEBUG = env_bool("DEBUG", True)
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "django_q",
    "accounts",
    "stores",
    "catalog",
    "cart",
    "orders",
    "payments",
    "parcels",
    "core",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",  # serves /static/ itself (no web-server setup needed)
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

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
                "core.context_processors.site",
                "cart.context_processors.cart",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# SQLite by default; set DB_ENGINE=mysql (and DB_* values) to use MySQL instead.
if os.environ.get("DB_ENGINE", "sqlite").lower() == "mysql":
    try:
        import MySQLdb  # noqa: F401  (mysqlclient, if it could be installed)
    except ImportError:
        # Shared hosting usually can't compile mysqlclient, so use pure-Python PyMySQL in its place.
        import pymysql

        pymysql.version_info = (2, 2, 1, "final", 0)  # Django checks for mysqlclient 2.2.1+
        pymysql.install_as_MySQLdb()
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.mysql",
            "NAME": os.environ.get("DB_NAME", "wanzam"),
            "USER": os.environ.get("DB_USER", "root"),
            "PASSWORD": os.environ.get("DB_PASSWORD", ""),
            "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
            "PORT": os.environ.get("DB_PORT", "3306"),
            "OPTIONS": {"charset": "utf8mb4", "init_command": "SET sql_mode='STRICT_TRANS_TABLES'"},
            "CONN_MAX_AGE": int(os.environ.get("DB_CONN_MAX_AGE", "60")),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

# Database-backed cache: shared by all server processes (used for sign-in attempt limits).
# Create its table once with: python manage.py createcachetable
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "wanzam_cache",
    }
}
# Set true only when running behind a proxy/load balancer that sets X-Forwarded-For.
RATELIMIT_TRUST_X_FORWARDED_FOR = env_bool("RATELIMIT_TRUST_X_FORWARDED_FOR", False)

AUTH_USER_MODEL = "accounts.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "core:home"
LOGOUT_REDIRECT_URL = "core:home"

LANGUAGE_CODE = "en-us"
TIME_ZONE = os.environ.get("TIME_ZONE", "Africa/Accra")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = Path(os.environ.get("STATIC_ROOT", BASE_DIR / "staticfiles"))
MEDIA_URL = "media/"
MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", BASE_DIR / "media"))
# Let Django serve uploaded photos when DEBUG is off. Needed on shared hosting unless MEDIA_ROOT is a folder
# the web server already serves (e.g. public_html/media). Fine for a small shop.
SERVE_MEDIA = env_bool("SERVE_MEDIA", False)
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Email ---
# In development, emails are saved as files in sent_emails/ so you can open and read them.
# For real sending set EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend and the EMAIL_* values.
EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.filebased.EmailBackend")
EMAIL_FILE_PATH = BASE_DIR / "sent_emails"
EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)  # port 465 (e.g. cPanel mail); then set EMAIL_USE_TLS=false
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "Wanzam <no-reply@wanzam.com>")
# Full address of the site, used for links inside emails.
SITE_URL = os.environ.get("SITE_URL", "http://127.0.0.1:8001").rstrip("/")
# Who on your team gets a copy of every new order (comma-separated). Empty = nobody.
ORDER_NOTIFICATION_EMAILS = [
    e.strip() for e in os.environ.get("ORDER_NOTIFICATION_EMAILS", "").split(",") if e.strip()
]

# --- Text messages (SMS) ---
# file (default: saved to sent_sms/sms.log), console, letsfish, arkesel, twilio or disabled. See core/sms.py.
SMS_BACKEND = os.environ.get("SMS_BACKEND", "file").strip().lower()
SMS_FILE_PATH = BASE_DIR / "sent_sms"
# Name shown as the sender (max 11 letters/digits; register it with your provider first).
SMS_SENDER_ID = os.environ.get("SMS_SENDER_ID", "Wanzam")
# Numbers written without a country code (e.g. 024 123 4567) are treated as this country.
SMS_DEFAULT_COUNTRY_CODE = os.environ.get("SMS_DEFAULT_COUNTRY_CODE", "233")
# LetsFish / Fish Africa: dashboard > Settings > Applications > Default App
LETSFISH_APP_ID = os.environ.get("LETSFISH_APP_ID", "")
LETSFISH_APP_SECRET = os.environ.get("LETSFISH_APP_SECRET", "")
ARKESEL_API_KEY = os.environ.get("ARKESEL_API_KEY", "")
TWILIO_ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN", "")
TWILIO_FROM = os.environ.get("TWILIO_FROM", "")  # a Twilio number; empty = use SMS_SENDER_ID
# Team phones that get a short text for every new order (comma-separated). Empty = nobody.
ORDER_NOTIFICATION_PHONES = [
    p.strip() for p in os.environ.get("ORDER_NOTIFICATION_PHONES", "").split(",") if p.strip()
]

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {
        # Server errors go to the console, which Passenger writes to stderr.log on shared hosting.
        "django.request": {"handlers": ["console"], "level": "ERROR"},
        "orders.notifications": {"handlers": ["console"], "level": "INFO"},
        "core.sms": {"handlers": ["console"], "level": "INFO"},
        "parcels.notifications": {"handlers": ["console"], "level": "INFO"},
    },
}

# --- Store ---
SITE_NAME = os.environ.get("SITE_NAME", "Wanzam")

# Parcel tracking map tiles. OpenStreetMap's own tiles are fine for light use; for a busy live site use a tile
# provider (MapTiler, Stadia, Thunderforest...) and put its URL and attribution here.
MAP_TILE_URL = os.environ.get("MAP_TILE_URL", "https://tile.openstreetmap.org/{z}/{x}/{y}.png")
MAP_TILE_ATTRIBUTION = os.environ.get(
    "MAP_TILE_ATTRIBUTION", '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
)
CURRENCY = os.environ.get("CURRENCY", "GHS")
CURRENCY_SYMBOL = os.environ.get("CURRENCY_SYMBOL", "GH₵")
# Platform commission taken from each vendor sale, in percent.
MARKETPLACE_COMMISSION_PERCENT = os.environ.get("MARKETPLACE_COMMISSION_PERCENT", "10")
SHIPPING_FLAT_FEE = os.environ.get("SHIPPING_FLAT_FEE", "20.00")
FREE_SHIPPING_OVER = os.environ.get("FREE_SHIPPING_OVER", "500.00")

# --- Wanzam Parcels ---
PARCEL_PICKUP_FEE = os.environ.get("PARCEL_PICKUP_FEE", "10.00")  # extra when a rider collects from the sender
PARCEL_INSURANCE_PERCENT = os.environ.get("PARCEL_INSURANCE_PERCENT", "1.5")  # of the declared value
PARCEL_INSURANCE_MIN_FEE = os.environ.get("PARCEL_INSURANCE_MIN_FEE", "5.00")
PARCEL_MAX_WEIGHT_KG = int(os.environ.get("PARCEL_MAX_WEIGHT_KG", "30"))
PARCEL_MAX_DECLARED_VALUE = int(os.environ.get("PARCEL_MAX_DECLARED_VALUE", "20000"))

# --- PaySwitch / theteller (Mobile Money + cards). Leave any of the three empty to hide the option. ---
PAYSWITCH_MERCHANT_ID = os.environ.get("PAYSWITCH_MERCHANT_ID", "")
PAYSWITCH_API_USER = os.environ.get("PAYSWITCH_API_USER", "")
PAYSWITCH_API_KEY = os.environ.get("PAYSWITCH_API_KEY", "")
PAYSWITCH_TEST_MODE = env_bool("PAYSWITCH_TEST_MODE", True)  # test.theteller.net until you go live
# Only set these if PaySwitch gives you different addresses ({transaction_id} is filled in).
PAYSWITCH_INITIATE_URL = os.environ.get("PAYSWITCH_INITIATE_URL", "")
PAYSWITCH_STATUS_URL = os.environ.get("PAYSWITCH_STATUS_URL", "")

if not DEBUG:
    SESSION_COOKIE_SECURE = env_bool("SECURE_COOKIES", True)
    CSRF_COOKIE_SECURE = env_bool("SECURE_COOKIES", True)
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", False)
    SECURE_CONTENT_TYPE_NOSNIFF = True

# --- Vendor payouts ---
# Days after delivery before an item's earnings can be paid out (time for returns and complaints).
PAYOUT_HOLD_DAYS = int(os.environ.get("PAYOUT_HOLD_DAYS", "3"))

# --- Background tasks (django-q2) ---
# true: emails and texts are queued and sent by the worker (run `python manage.py qcluster` next to the
# web server). false: they are sent during the request, as before. Queued tasks are kept in the database.
BACKGROUND_TASKS = os.environ.get("BACKGROUND_TASKS", "false").strip().lower() == "true"
Q_CLUSTER = {
    "name": "wanzam",
    "orm": "default",       # use the site's database as the queue: no Redis needed
    "workers": int(os.environ.get("QCLUSTER_WORKERS", "2")),
    "timeout": 60,          # seconds one task may run
    "retry": 120,           # re-run a task the worker lost after this many seconds (must exceed timeout)
    "max_attempts": 3,
    "save_limit": 500,      # successful tasks kept for the admin
    "catch_up": False,      # after downtime, run a missed schedule once, not once per missed slot
}
