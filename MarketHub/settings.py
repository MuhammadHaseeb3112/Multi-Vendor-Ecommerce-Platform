import os
import sys
from pathlib import Path

from django.contrib.messages import constants as messages
from django.core.exceptions import ImproperlyConfigured
from django.utils.csp import CSP
from dotenv import load_dotenv

# ==========================================================
# Base Directory
# ==========================================================
BASE_DIR = Path(__file__).resolve().parent.parent

ENV_FILE = BASE_DIR / ".env"
load_dotenv(dotenv_path=ENV_FILE)



# ==========================================================
# Security
# ==========================================================
DEBUG = os.getenv("DEBUG", "False").lower() in ("1", "true", "yes")

SECRET_KEY = os.getenv("SECRET_KEY")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("SECRET_KEY must be set when DEBUG is off.")
    SECRET_KEY = "django-insecure-dev-only-key"

ALLOWED_HOSTS = [h.strip() for h in os.getenv("ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]

if not DEBUG:
    SESSION_COOKIE_SECURE = os.getenv("SECURE_COOKIES", "True") == "True"
    CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    # HSTS: browsers use HTTPS only for this site and its subdomains for a
    # year. Sent on HTTPS responses only. HSTS_SECONDS=0 turns it off.
    SECURE_HSTS_SECONDS = int(os.getenv("HSTS_SECONDS", str(60 * 60 * 24 * 365)))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True

# Content-Security-Policy (Django's built-in CSP middleware). Everything is
# served from our own domain; the only third party is the OpenWidget chat
# (script from cdn/api.openwidget.com, its window in an iframe).
# Inline <script> blocks carry a per-request nonce ({{ csp_nonce }}); there
# are no inline event handlers (static/js/site.js handles data-confirm,
# data-autosubmit, ...), so scripts need no 'unsafe-inline'. Inline style
# attributes are still allowed for styles.
OPENWIDGET = "https://*.openwidget.com"
SECURE_CSP = {
    "default-src": [CSP.SELF],
    "script-src": [CSP.SELF, CSP.NONCE, "https://cdn.openwidget.com", "https://api.openwidget.com"],
    "style-src": [CSP.SELF, CSP.UNSAFE_INLINE],
    "img-src": [CSP.SELF, "data:", OPENWIDGET],
    "font-src": [CSP.SELF],
    "connect-src": [CSP.SELF, OPENWIDGET, "wss://*.openwidget.com"],
    "frame-src": ["https://cdn.openwidget.com"],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.SELF],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
}


# Application definition

INSTALLED_APPS = [

    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.sitemaps',
    'django.contrib.postgres',
    'api',
    'crispy_forms',
    'crispy_bootstrap5',
    'widget_tweaks',
]
CART_SESSION_ID = "cart"


CRISPY_ALLOWED_TEMPLATE_PACKS = "bootstrap5"
CRISPY_TEMPLATE_PACK = "bootstrap5"
MIDDLEWARE = [
    'api.observability.RequestIDMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'django.middleware.csp.ContentSecurityPolicyMiddleware',
]
MIDDLEWARE += [
    'api.middleware.MediaCacheMiddleware',
    'api.sandbox.SandboxMiddleware',
    'api.middleware.CartMiddleware',
    'api.middleware.DemoGuardMiddleware',
    'api.middleware.VendorAreaMiddleware',
]

ROOT_URLCONF = 'MarketHub.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
         'DIRS': [os.path.join(BASE_DIR, 'templates')],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.template.context_processors.csp',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'api.context_processors.cart_total_items',
                'api.context_processors.categories',
                'api.context_processors.demo',
                'api.context_processors.monitoring',
            ],
        },
    },
]

WSGI_APPLICATION = 'MarketHub.wsgi.application'


# Database
# https://docs.djangoproject.com/en/5.2/ref/settings/#databases

# Cache: stored in the database so login throttling is shared by all workers.
# Create the table once with `python manage.py createcachetable` (Docker does it).
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "django_cache",
    }
}
# Redis when REDIS_URL is set (production): page caches and the login/sign-up
# limits then live in Redis, still shared by all workers.
REDIS_URL = os.getenv("REDIS_URL", "")
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
            "KEY_PREFIX": "markethub",
            "TIMEOUT": 300,
        }
    }
    # Sessions are still saved in the database, but read from Redis: one
    # database query less on every signed-in page.
    SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"

# Brute-force protection for the login form (see api/ratelimit.py)
LOGIN_MAX_FAILURES = 5
LOGIN_MAX_FAILURES_PER_IP = 5
LOGIN_LOCKOUT_SECONDS = 15 * 60
# Sign-ups (customer + vendor) and password-reset emails, per hour.
REGISTER_MAX_PER_IP_PER_HOUR = 10
PASSWORD_RESET_MAX_PER_IP_PER_HOUR = 5
PASSWORD_RESET_MAX_PER_EMAIL_PER_HOUR = 3
# Guest receipt lookups (order number + email) per hour.
RECEIPT_LOOKUPS_PER_IP_PER_HOUR = 20
# Set True only when the app sits behind your own reverse proxy (Caddy/nginx).
TRUSTED_PROXY = os.getenv("TRUSTED_PROXY", "False").lower() in ("1", "true", "yes")

# PostgreSQL when POSTGRES_DB is set (Docker / production), SQLite otherwise.
if os.getenv("POSTGRES_DB"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("POSTGRES_DB"),
            "USER": os.getenv("POSTGRES_USER", "postgres"),
            "PASSWORD": os.getenv("POSTGRES_PASSWORD", ""),
            "HOST": os.getenv("POSTGRES_HOST", "localhost"),
            "PORT": os.getenv("POSTGRES_PORT", "5432"),
            "CONN_MAX_AGE": 60,
            "CONN_HEALTH_CHECKS": True,
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }
AUTH_USER_MODEL = 'api.CustomUser'
MESSAGE_TAGS = {
    messages.DEBUG: 'secondary',
    messages.INFO: 'info',
    messages.SUCCESS: 'success',
    messages.WARNING: 'warning',
    messages.ERROR: 'danger',
}

# Password validation
# https://docs.djangoproject.com/en/5.2/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Internationalization
# https://docs.djangoproject.com/en/5.2/topics/i18n/

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'Asia/Karachi'

USE_I18N = True

USE_TZ = True


# ==========================================================
# Email
# ==========================================================
# Public demo: shared demo logins (see `manage.py seed_demo`), no outgoing
# email, and account/user management locked so visitors can't break it.
DEMO_MODE = os.getenv("DEMO_MODE", "False").lower() in ("1", "true", "yes")
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD", "DemoPass123!")

EMAIL_BACKEND = (
    "django.core.mail.backends.dummy.EmailBackend" if DEMO_MODE
    else "django.core.mail.backends.smtp.EmailBackend"
)

EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", 587))

EMAIL_USE_TLS = True
EMAIL_USE_SSL = False

EMAIL_TIMEOUT = 30

EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD")

DEFAULT_FROM_EMAIL = EMAIL_HOST_USER
CONTACT_RECIPIENT_EMAIL = os.getenv(
    "CONTACT_RECIPIENT_EMAIL",
    EMAIL_HOST_USER
)

ADMIN_EMAIL = os.getenv(
    "ADMIN_EMAIL",
    EMAIL_HOST_USER
)

# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/5.2/howto/static-files/

STATIC_URL = "static/"

STATICFILES_DIRS = [
    BASE_DIR / "static",
]

STATIC_ROOT = BASE_DIR / "staticfiles"

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
# Hashed static file names (long browser caching). Not strict, so a missing
# file can never take a page down.
WHITENOISE_MANIFEST_STRICT = False

# Tests render templates without running collectstatic first.
if "test" in sys.argv:
    STORAGES["staticfiles"] = {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}


# Make sure you have the following settings:
MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')
LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/'  # after login
LOGOUT_REDIRECT_URL = '/'     # after logout

# Default primary key field type
# https://docs.djangoproject.com/en/5.2/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'


# ---------------------------------------------------------------------------
# Logging: one JSON object per line with the request ID (api/observability.py).
# LOG_FORMAT=text gives plain lines (default when DEBUG is on).
# ---------------------------------------------------------------------------
LOG_FORMAT = os.getenv("LOG_FORMAT", "text" if DEBUG else "json")
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"request_id": {"()": "api.observability.RequestIDFilter"}},
    "formatters": {
        "json": {"()": "api.observability.JSONFormatter"},
        "text": {"format": "%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": LOG_FORMAT,
            "filters": ["request_id"],
        },
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        # Our own access line replaces Django's request log and Gunicorn's.
        "django.server": {"level": "WARNING"},
        "markethub.access": {"level": "WARNING" if "test" in sys.argv else "INFO"},
        # Expected 404/429s in the test run are noise.
        "django.request": {"level": "ERROR" if "test" in sys.argv else "WARNING"},
    },
}

# ---------------------------------------------------------------------------
# Error reporting (Sentry). Off unless SENTRY_DSN is set. The browser side
# uses SENTRY_FRONTEND_DSN (or the same DSN) and a self-hosted SDK file.
# ---------------------------------------------------------------------------
SENTRY_DSN = os.getenv("SENTRY_DSN", "")
SENTRY_FRONTEND_DSN = os.getenv("SENTRY_FRONTEND_DSN", SENTRY_DSN)
SENTRY_ENVIRONMENT = os.getenv("SENTRY_ENVIRONMENT", "production" if not DEBUG else "development")
SENTRY_RELEASE = os.getenv("GIT_SHA", "")
if SENTRY_DSN and "test" not in sys.argv:
    from api.observability import init_sentry
    init_sentry(SENTRY_DSN, SENTRY_ENVIRONMENT, SENTRY_RELEASE,
                float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0")))
if SENTRY_FRONTEND_DSN:
    # The browser SDK posts errors to the DSN's host: allow only that host.
    from urllib.parse import urlsplit
    SECURE_CSP["connect-src"].append(f"https://{urlsplit(SENTRY_FRONTEND_DSN).hostname}")

# ---------------------------------------------------------------------------
# Development only: Django Debug Toolbar (pip install -r requirements-dev.txt).
# Shows the SQL each page runs, to catch N+1 queries.
# ---------------------------------------------------------------------------
ENABLE_DEBUG_TOOLBAR = DEBUG and os.getenv("DEBUG_TOOLBAR", "True") == "True" and "test" not in sys.argv
if ENABLE_DEBUG_TOOLBAR:
    try:
        import debug_toolbar  # noqa: F401
    except ImportError:
        ENABLE_DEBUG_TOOLBAR = False
if ENABLE_DEBUG_TOOLBAR:
    INSTALLED_APPS.append("debug_toolbar")
    MIDDLEWARE.insert(1, "debug_toolbar.middleware.DebugToolbarMiddleware")
    INTERNAL_IPS = ["127.0.0.1"]

