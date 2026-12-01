import os
from decimal import Decimal
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path):
    """Minimal .env reader (KEY=VALUE per line). Real environment variables win over the file."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(BASE_DIR / ".env")

# Read from the environment; the fallbacks are for local development only.
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-only-insecure-key-change-me")
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = [h for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "").split(",") if h]
if DEBUG and not ALLOWED_HOSTS:
    ALLOWED_HOSTS = ["localhost", "127.0.0.1"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework.authtoken",
    "station",
    "supply",
    "hr",
    "assets",
    "insights",
    "notify",
    "api",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "station.middleware.StationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "station.context.roles",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# PostgreSQL is the database. Connection details come from the environment (see .env.example).
# DB_ENGINE=sqlite exists only so the tests / a quick demo can run on a machine without PostgreSQL.
if os.environ.get("DB_ENGINE", "postgres") == "sqlite":
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("DB_NAME", "fuel_station"),
            "USER": os.environ.get("DB_USER", "postgres"),
            "PASSWORD": os.environ.get("DB_PASSWORD", ""),
            "HOST": os.environ.get("DB_HOST", "localhost"),
            "PORT": os.environ.get("DB_PORT", "5432"),
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Dhaka"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = []
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Payroll rules (Bangladesh norms: 26 paid working days a month, overtime at 2x the ordinary hourly rate).
WORKING_DAYS_PER_MONTH = 26
OVERTIME_MULTIPLIER = 2

# AI assistant. Without a key the assistant is disabled; the statistical insights still work.
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
AI_MODEL = os.environ.get("AI_MODEL", "claude-opus-5-5")

# Cookies are shared across ports on the same host, so give them project-specific names
# to avoid clashing with other Django apps running on localhost.
SESSION_COOKIE_NAME = "station_sessionid"
CSRF_COOKIE_NAME = "station_csrftoken"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"

# Shown in front of every money amount.
CURRENCY_SYMBOL = "৳"
STATION_NAME = os.environ.get("STATION_NAME", "T-Islam Fuel and LPG Filling Station")
# Shown on the login page and the "Our station" page. STATION_MAP_QUERY is what Google Maps should show:
# either "latitude,longitude" (most exact) or a place name / address. STATION_MAP_LINK is the share link that opens it.
STATION_ADDRESS = os.environ.get("STATION_ADDRESS", "")
STATION_PHONE = os.environ.get("STATION_PHONE", "")
STATION_MAP_QUERY = os.environ.get("STATION_MAP_QUERY", "")
STATION_MAP_LINK = os.environ.get("STATION_MAP_LINK", "")
STATION_BIN = os.environ.get("STATION_BIN", "")  # VAT registration number printed on receipts

# --- VAT and discounts ---
# True: shelf prices already include VAT (usual for pump prices), so VAT is shown as part of the total.
# False: VAT is added on top of the price.
PRICES_INCLUDE_VAT = os.environ.get("PRICES_INCLUDE_VAT", "1") == "1"
# A cashier may give a discount of up to this % of a sale; managers have no limit (up to the sale amount).
CASHIER_MAX_DISCOUNT_PERCENT = int(os.environ.get("CASHIER_MAX_DISCOUNT_PERCENT", "3"))

# --- Shifts and pump meters ---
REQUIRE_OPEN_SHIFT = os.environ.get("REQUIRE_OPEN_SHIFT", "0") == "1"  # block sales while no shift is open
# A pump meter and the recorded sales may differ by this much before the difference is flagged:
METER_TOLERANCE_PERCENT = Decimal(os.environ.get("METER_TOLERANCE_PERCENT", "0.5"))
METER_TOLERANCE_LITRES = Decimal(os.environ.get("METER_TOLERANCE_LITRES", "3"))

# --- SMS (see notify/) ---
SMS_BACKEND = os.environ.get("SMS_BACKEND", "console")  # "console" only records messages; "http" calls your gateway
SMS_HTTP_URL = os.environ.get("SMS_HTTP_URL", "")
SMS_HTTP_METHOD = os.environ.get("SMS_HTTP_METHOD", "POST")
# JSON object of request fields; {to} {message} {key} {sender} are filled in. Check your provider's documentation.
SMS_HTTP_PARAMS = os.environ.get("SMS_HTTP_PARAMS", '{"api_key": "{key}", "to": "{to}", "message": "{message}", "sender_id": "{sender}"}')
SMS_HTTP_SUCCESS_TEXT = os.environ.get("SMS_HTTP_SUCCESS_TEXT", "")  # if set, the reply must contain this text
SMS_API_KEY = os.environ.get("SMS_API_KEY", "")
SMS_SENDER_ID = os.environ.get("SMS_SENDER_ID", "")
SMS_ALERT_NUMBERS = [n.strip() for n in os.environ.get("SMS_ALERT_NUMBERS", "").split(",") if n.strip()]  # managers' phones
SMS_ON_CREDIT_SALE = os.environ.get("SMS_ON_CREDIT_SALE", "1") == "1"
SMS_ON_PAYMENT = os.environ.get("SMS_ON_PAYMENT", "1") == "1"
SMS_ON_LOW_STOCK = os.environ.get("SMS_ON_LOW_STOCK", "1") == "1"

# --- Receipt printer (ESC/POS thermal printer on the network) ---
RECEIPT_PRINTER_HOST = os.environ.get("RECEIPT_PRINTER_HOST", "")
RECEIPT_PRINTER_PORT = int(os.environ.get("RECEIPT_PRINTER_PORT", "9100"))
RECEIPT_WIDTH = int(os.environ.get("RECEIPT_WIDTH", "42"))  # characters per line: 42 or 48 for 80 mm paper, 32 for 58 mm

if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True


# --- REST API (see api/) ---
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.TokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.UserRateThrottle", "rest_framework.throttling.AnonRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {"user": "600/hour", "anon": "30/hour"},
    # JSON only: the HTML "browsable API" would render forms after the station scope has ended.
    "DEFAULT_RENDERER_CLASSES": ["api.renderers.JSONRenderer"],
}
