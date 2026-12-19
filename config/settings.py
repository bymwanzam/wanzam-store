"""Wanzam store settings. Values that differ per machine come from .env (see .env.example)."""
import os
from pathlib import Path

from dotenv import dotenv_values

BASE_DIR = Path(__file__).resolve().parent.parent
# .env is read into a dict, not copied into os.environ: on hosts that start Python with an ASCII locale
# (cPanel/Passenger), os.environ can't hold characters like the cedi sign and the app would fail to start.
_DOTENV = {k: v for k, v in dotenv_values(BASE_DIR / ".env", encoding="utf-8").items() if v is not None}


def env(name, default=None):
    """A setting from the real environment, else from .env, else the default."""
    return os.environ.get(name, _DOTENV.get(name, default))


def env_bool(name, default=False):
    return env(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


SECRET_KEY = env("SECRET_KEY", "dev-only-insecure-key-change-me")
DEBUG = env_bool("DEBUG", True)
ALLOWED_HOSTS = [h.strip() for h in env("ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in env("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]
# An expired form token sends the shopper back with a "please try again" message instead of a bare 403 page.
CSRF_FAILURE_VIEW = "core.views.csrf_failure"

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
    "chat",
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
    "core.middleware.IdleLogoutMiddleware",  # signs out after IDLE_LOGOUT_SECONDS without activity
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
if env("DB_ENGINE", "sqlite").lower() == "mysql":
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
            "NAME": env("DB_NAME", "wanzam"),
            "USER": env("DB_USER", "root"),
            "PASSWORD": env("DB_PASSWORD", ""),
            "HOST": env("DB_HOST", "127.0.0.1"),
            "PORT": env("DB_PORT", "3306"),
            "OPTIONS": {"charset": "utf8mb4", "init_command": "SET sql_mode='STRICT_TRANS_TABLES'"},
            "CONN_MAX_AGE": int(env("DB_CONN_MAX_AGE", "60")),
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
# Signed-in people are warned after IDLE_WARNING_SECONDS without activity and signed out after IDLE_LOGOUT_SECONDS.
IDLE_WARNING_SECONDS = int(env("IDLE_WARNING_SECONDS", "480"))  # 8 minutes
IDLE_LOGOUT_SECONDS = int(env("IDLE_LOGOUT_SECONDS", "600"))  # 10 minutes

LANGUAGE_CODE = "en-us"
TIME_ZONE = env("TIME_ZONE", "Africa/Accra")
USE_I18N = True
USE_TZ = True
# Shared-hosting MySQL/MariaDB has no time zone tables, so CONVERT_TZ() gives NULL and date queries crash
# ("Database returned an invalid datetime value"). For a zone that is always UTC+0 (Ghana has no summer time),
# saying the database is in that zone skips the conversion and leaves every stored time unchanged.
if DATABASES["default"]["ENGINE"].endswith("mysql") and TIME_ZONE in ("Africa/Accra", "UTC"):
    DATABASES["default"]["TIME_ZONE"] = TIME_ZONE

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = Path(env("STATIC_ROOT", BASE_DIR / "staticfiles"))
MEDIA_URL = "media/"
MEDIA_ROOT = Path(env("MEDIA_ROOT", BASE_DIR / "media"))
# Let Django serve uploaded photos when DEBUG is off. Needed on shared hosting unless MEDIA_ROOT is a folder
# the web server already serves (e.g. public_html/media). Fine for a small shop.
SERVE_MEDIA = env_bool("SERVE_MEDIA", False)
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "config.storage.VersionedStaticFilesStorage"},  # see config/storage.py
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Email ---
# In development, emails are saved as files in sent_emails/ so you can open and read them.
# For real sending set EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend and the EMAIL_* values.
EMAIL_BACKEND = env("EMAIL_BACKEND", "django.core.mail.backends.filebased.EmailBackend")
EMAIL_FILE_PATH = BASE_DIR / "sent_emails"
EMAIL_HOST = env("EMAIL_HOST", "")
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)  # port 465 (e.g. cPanel mail); then set EMAIL_USE_TLS=false
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "Wanzam <no-reply@wanzam.com>")
# Full address of the site, used for links inside emails.
SITE_URL = env("SITE_URL", "http://127.0.0.1:8001").rstrip("/")
# true = send example.com to www.example.com, so the whole site lives on one address (carts and
# sign-ins don't carry between the two). Set SITE_URL to the www address too.
PREPEND_WWW = env_bool("PREPEND_WWW", False)
# Who on your team gets a copy of every new order (comma-separated). Empty = nobody.
ORDER_NOTIFICATION_EMAILS = [
    e.strip() for e in env("ORDER_NOTIFICATION_EMAILS", "").split(",") if e.strip()
]

# --- Text messages (SMS) ---
# file (default: saved to sent_sms/sms.log), console, letsfish, arkesel, twilio or disabled. See core/sms.py.
SMS_BACKEND = env("SMS_BACKEND", "file").strip().lower()
SMS_FILE_PATH = BASE_DIR / "sent_sms"
# Name shown as the sender (max 11 letters/digits; register it with your provider first).
SMS_SENDER_ID = env("SMS_SENDER_ID", "Wanzam")
# Numbers written without a country code (e.g. 024 123 4567) are treated as this country.
SMS_DEFAULT_COUNTRY_CODE = env("SMS_DEFAULT_COUNTRY_CODE", "233")
# LetsFish / Fish Africa: dashboard > Settings > Applications > Default App
LETSFISH_APP_ID = env("LETSFISH_APP_ID", "")
LETSFISH_APP_SECRET = env("LETSFISH_APP_SECRET", "")
ARKESEL_API_KEY = env("ARKESEL_API_KEY", "")
TWILIO_ACCOUNT_SID = env("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = env("TWILIO_AUTH_TOKEN", "")
TWILIO_FROM = env("TWILIO_FROM", "")  # a Twilio number; empty = use SMS_SENDER_ID
# Team phones that get a short text for every new order (comma-separated). Empty = nobody.
ORDER_NOTIFICATION_PHONES = [
    p.strip() for p in env("ORDER_NOTIFICATION_PHONES", "").split(",") if p.strip()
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
        "core.views": {"handlers": ["console"], "level": "INFO"},  # CSRF failures, with the reason
        "parcels.notifications": {"handlers": ["console"], "level": "INFO"},
    },
}

# --- Store ---
SITE_NAME = env("SITE_NAME", "Wanzam")

# Parcel tracking map tiles. OpenStreetMap's own tiles are fine for light use; for a busy live site use a tile
# provider (MapTiler, Stadia, Thunderforest...) and put its URL and attribution here.
MAP_TILE_URL = env("MAP_TILE_URL", "https://tile.openstreetmap.org/{z}/{x}/{y}.png")
MAP_TILE_ATTRIBUTION = env(
    "MAP_TILE_ATTRIBUTION", '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
)
CURRENCY = env("CURRENCY", "GHS")
CURRENCY_SYMBOL = env("CURRENCY_SYMBOL", "GH₵")
# Platform commission taken from each vendor sale, in percent.
MARKETPLACE_COMMISSION_PERCENT = env("MARKETPLACE_COMMISSION_PERCENT", "10")
SHIPPING_FLAT_FEE = env("SHIPPING_FLAT_FEE", "20.00")
FREE_SHIPPING_OVER = env("FREE_SHIPPING_OVER", "500.00")
# Heavier orders cost more: the fee covers SHIPPING_INCLUDED_KG, then SHIPPING_PER_EXTRA_KG per extra kg (or part).
SHIPPING_INCLUDED_KG = env("SHIPPING_INCLUDED_KG", "2")
SHIPPING_PER_EXTRA_KG = env("SHIPPING_PER_EXTRA_KG", "5.00")

# --- Wanzam Parcels ---
PARCEL_PICKUP_FEE = env("PARCEL_PICKUP_FEE", "10.00")  # extra when a rider collects from the sender
PARCEL_INSURANCE_PERCENT = env("PARCEL_INSURANCE_PERCENT", "1.5")  # of the declared value
PARCEL_INSURANCE_MIN_FEE = env("PARCEL_INSURANCE_MIN_FEE", "5.00")
PARCEL_MAX_WEIGHT_KG = int(env("PARCEL_MAX_WEIGHT_KG", "30"))
PARCEL_MAX_DECLARED_VALUE = int(env("PARCEL_MAX_DECLARED_VALUE", "20000"))

# --- Paystack (Mobile Money + cards). Leave the secret key empty to offer cash only. ---
# Use the sk_test_ key until you go live, then the sk_live_ key. Webhook URL: <site>/payments/paystack/webhook/
PAYSTACK_SECRET_KEY = env("PAYSTACK_SECRET_KEY", "")

# --- Sign in with Google. Leave either empty to hide the button. ---
# Google Cloud Console > APIs & Services > Credentials > OAuth client ID (Web application).
# Authorised redirect URI: <SITE_URL>/accounts/google/callback/
GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = env("GOOGLE_CLIENT_SECRET", "")

if not DEBUG:
    SESSION_COOKIE_SECURE = env_bool("SECURE_COOKIES", True)
    CSRF_COOKIE_SECURE = env_bool("SECURE_COOKIES", True)
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", False)
    SECURE_CONTENT_TYPE_NOSNIFF = True
    # Tell browsers to use HTTPS only. Turn on (e.g. 2592000 = 30 days) once HTTPS works everywhere; hard to undo.
    SECURE_HSTS_SECONDS = int(env("SECURE_HSTS_SECONDS", "0"))

# django_q's task table has a conditional index that MariaDB/MySQL just skips; harmless.
SILENCED_SYSTEM_CHECKS = ["models.W037"]
if not DEBUG and not SECURE_HSTS_SECONDS:
    SILENCED_SYSTEM_CHECKS.append("security.W004")  # HSTS left off on purpose until HTTPS is proven

# --- Vendor payouts ---
# Days after delivery before an item's earnings can be paid out (time for returns and complaints).
PAYOUT_HOLD_DAYS = int(env("PAYOUT_HOLD_DAYS", "3"))

# --- Background tasks (django-q2) ---
# true: emails and texts are queued and sent by the worker (run `python manage.py qcluster` next to the
# web server). false: they are sent during the request, as before. Queued tasks are kept in the database.
BACKGROUND_TASKS = env("BACKGROUND_TASKS", "false").strip().lower() == "true"
Q_CLUSTER = {
    "name": "wanzam",
    "orm": "default",       # use the site's database as the queue: no Redis needed
    "workers": int(env("QCLUSTER_WORKERS", "2")),
    "timeout": 60,          # seconds one task may run
    "retry": 120,           # re-run a task the worker lost after this many seconds (must exceed timeout)
    "max_attempts": 3,
    "save_limit": 500,      # successful tasks kept for the admin
    "catch_up": False,      # after downtime, run a missed schedule once, not once per missed slot
}
