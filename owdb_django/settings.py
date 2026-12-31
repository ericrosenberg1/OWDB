import ipaddress
import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

# Load .env (project-root) into os.environ for local dev. In docker-compose
# the env is loaded by the compose runtime, so this is a no-op there.
try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env", override=False)
except ImportError:
    pass

# =============================================================================
# Core Settings
# =============================================================================

# Toggle debug via APP_ENV; defaults to True unless APP_ENV=production. The Docker image
# sets APP_ENV=production, so a container that loses its env file stays in production mode.
APP_ENV = os.getenv("APP_ENV", "development")
DEBUG = APP_ENV != "production"

# Anyone can read these keys in the public repo, so only local work may run on one. We stop
# here and not only in checks.py, because Gunicorn never runs Django's system checks.
_DEV_SECRET_KEY = "django-insecure-development-key-change-in-production"
_PUBLIC_SECRET_KEYS = {_DEV_SECRET_KEY, "your-super-secret-key-change-in-production"}
SECRET_KEY = os.getenv("APP_SECRET_KEY") or _DEV_SECRET_KEY
if SECRET_KEY in _PUBLIC_SECRET_KEYS and APP_ENV not in {"development", "test"}:
    raise ImproperlyConfigured(
        "APP_SECRET_KEY is missing or public. Set APP_SECRET_KEY to a unique random value, "
        "or set APP_ENV=development for local work."
    )

ALLOWED_HOSTS = [
    "wrestlingdb.org",
    "www.wrestlingdb.org",
    "localhost",
    "127.0.0.1",
    "0.0.0.0",
    "web",  # Docker service hostname for internal API calls
]

# Add any extra hosts from environment
EXTRA_HOSTS = os.getenv("EXTRA_ALLOWED_HOSTS", "")
if EXTRA_HOSTS:
    ALLOWED_HOSTS.extend(EXTRA_HOSTS.split(","))

# =============================================================================
# Security Settings (Production)
# =============================================================================

# If behind a reverse proxy (Traefik, Nginx, Caddy)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Do NOT trust X-Forwarded-Host (ROS-2862). Production is cloudflared talking
# straight to `web:8000` with no nginx/Traefik in between, and the tunnel
# forwards client headers verbatim — it neither strips nor rewrites
# X-Forwarded-Host. With this True, `request.get_host()` returned whatever any
# internet client put in that header, so a scanner's forged
# `X-Forwarded-Host: <attacker value>` reached Django's host validation and
# raised DisallowedHost from CanonicalHostMiddleware (Sentry OWDB-F).
#
# The real `Host` header is the trustworthy source here: Cloudflare routes to
# this origin by Host/SNI, so a client cannot forge it past the edge, and the
# cloudflared ingress rules key on it. ALLOWED_HOSTS was the only thing
# stopping host-header poisoning of absolute URLs (password-reset links, the
# canonical 301 target, the login open-redirect guard) — that is a backstop,
# not a design.
#
# USE_X_FORWARDED_PORT stays on: cloudflared traffic always carries a `Host`
# header, so get_host() never reaches the SERVER_NAME branch where a forged
# port could matter, and the test suite's proxied_client() depends on it
# (see owdbapp/tests/proxied_client.py, ROS-1210).
USE_X_FORWARDED_HOST = False
USE_X_FORWARDED_PORT = True

# Peers allowed to name the visitor in CF-Connecting-IP (owdb_django/client_ip.py).
# cloudflared reaches Gunicorn from a private Docker address, so the default is the
# private ranges. A deploy that publishes the Gunicorn port without cloudflared in front
# should set TRUSTED_PROXY_CIDRS to an empty string, which trusts nobody.
TRUSTED_PROXY_NETWORKS = [
    ipaddress.ip_network(cidr.strip())
    for cidr in os.getenv(
        "TRUSTED_PROXY_CIDRS", "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7"
    ).split(",")
    if cidr.strip()
]

# CSRF trusted origins
CSRF_TRUSTED_ORIGINS = [
    "https://wrestlingdb.org",
    "https://www.wrestlingdb.org",
]

if not DEBUG:
    # Production security settings
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"
    SECURE_HSTS_SECONDS = 31536000  # 1 year
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # Prevent session hijacking
    SESSION_COOKIE_HTTPONLY = True
    CSRF_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    CSRF_COOKIE_SAMESITE = "Lax"
    # Redirect HTTP to HTTPS
    SECURE_SSL_REDIRECT = True
    # …except /health/. The container healthcheck and any other in-network
    # caller reaches gunicorn over plain HTTP on localhost:8000, where the
    # redirect fires and hands back a 301 before the view ever runs. `curl -f`
    # treats 3xx as success, so the check reported healthy for as long as
    # gunicorn could emit a redirect — including the six weeks the write path
    # was dead in ROS-1204. Exempting the path makes the endpoint honest for
    # every internal caller, not just the one curl. (ROS-1207)
    # Matched by SecurityMiddleware against request.path.lstrip("/").
    # /health/ready/ is exempt for the same reason — it is reached over plain
    # HTTP from inside the network, and a 301 would hide its verdict from the
    # humans and monitoring it exists for. (ROS-1209)
    SECURE_REDIRECT_EXEMPT = [r"^health/$", r"^health/ready/$"]

# Session security (applies to both dev and prod)
SESSION_COOKIE_AGE = 86400 * 14  # 14 days
SESSION_EXPIRE_AT_BROWSER_CLOSE = False
SESSION_SAVE_EVERY_REQUEST = True  # Refresh session on activity

# =============================================================================
# Application Definition
# =============================================================================

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "django.contrib.sitemaps",
    # Third party
    "rest_framework",
    "rest_framework.authtoken",
    "django_celery_beat",
    "storages",  # Cloud storage (Cloudflare R2)
    # Local
    "owdb_django.owdbapp",
    "owdb_django.wrestlebot",  # WrestleBot autonomous data enhancement
]

MIDDLEWARE = [
    # FIRST: bounce www.* hosts to the bare-domain canonical with 301.
    # Short-circuits the rest of the stack before sessions / CSRF run.
    "owdb_django.middleware.CanonicalHostMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",  # Serve static files efficiently
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "owdb_django.middleware.ContentSecurityPolicyMiddleware",  # CSP headers
]

ROOT_URLCONF = "owdb_django.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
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

WSGI_APPLICATION = "owdb_django.wsgi.application"

# =============================================================================
# Database Configuration
# Production / Docker: PostgreSQL. Local dev (APP_ENV=development without DB_HOST
# pointing at a live postgres): falls back to db.sqlite3 in repo root.
# =============================================================================

# SQLite by default (low-traffic OK); set DB_ENGINE=postgres in env to flip.
# The previous form forced SQLite-only-in-dev, which made shipping the dev
# corpus straight into the first production deploy harder than it needed to be.
USE_SQLITE = os.getenv("DB_ENGINE", "sqlite").lower() != "postgres"

# SQLite needs to create a rollback journal (`<db>-journal`) *next to* the
# database file on every write transaction, so the containing directory has to
# be writable by the app user — not just the .sqlite3 file itself. In the
# container image /app is owned by root:root 0755 while the app runs as
# `appuser`, so a DB at BASE_DIR/db.sqlite3 opens fine for reads and then fails
# every write with "attempt to write a readonly database" (older SQLite:
# "unable to open database file"). SQLITE_PATH lets the deploy point the DB at
# a writable, bind-mounted directory instead. Default keeps the repo-root path
# for local dev, where the checkout is writable.
SQLITE_PATH = os.getenv("SQLITE_PATH") or BASE_DIR / "db.sqlite3"

if USE_SQLITE:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": SQLITE_PATH,
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("DB_NAME", "owdb"),
            "USER": os.getenv("DB_USER", "owdb"),
            "PASSWORD": os.getenv("DB_PASSWORD", ""),
            "HOST": os.getenv("DB_HOST", "localhost"),
            "PORT": os.getenv("DB_PORT", "5432"),
            "CONN_MAX_AGE": 60,  # Connection pooling
            "OPTIONS": {
                "connect_timeout": 10,
            },
        }
    }

# =============================================================================
# Cache Configuration (Redis)
# =============================================================================

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

# Local dev (SQLite mode) skips Redis to keep setup minimal — uses locmem cache
# and DB-backed sessions instead.
if USE_SQLITE:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "owdb-local",
        }
    }
    SESSION_ENGINE = "django.contrib.sessions.backends.db"
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
            "KEY_PREFIX": "owdb",
        }
    }
    SESSION_ENGINE = "django.contrib.sessions.backends.cache"
    SESSION_CACHE_ALIAS = "default"

# =============================================================================
# Celery Configuration
# =============================================================================

CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", REDIS_URL)
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", REDIS_URL)
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = "UTC"
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = 30 * 60  # 30 minutes

# Celery Beat schedule - 2X FREQUENCY for faster database building
CELERY_BEAT_SCHEDULE = {
    "reset-daily-api-limits": {
        "task": "owdb_django.owdbapp.tasks.reset_daily_api_limits",
        "schedule": 86400.0,  # Every 24 hours
    },
    "warm-stats-cache": {
        "task": "owdb_django.owdbapp.tasks.warm_stats_cache",
        "schedule": 300.0,  # Every 5 minutes for real-time stats
    },
    "cleanup-inactive-api-keys": {
        "task": "owdb_django.owdbapp.tasks.cleanup_inactive_api_keys",
        "schedule": 604800.0,  # Every 7 days
    },
    # ==========================================================================
    # Legacy owdbapp scrapers RETIRED 2026-09-10 (Eric's call, options 1+2 of
    # docs/autonomy-schedule-consolidation.md). WrestleBot's JR covers the same
    # wrestlers, events and promotions from the same sources, with an accuracy
    # contract and a provenance trail the legacy path never had.
    #
    # Removed: scrape-wikipedia-{wrestlers,promotions,events},
    # scrape-cagematch-{wrestlers,events}, scrape-profightdb-{wrestlers,events}.
    #
    # This closes the one pair with no coordination at all: owdbapp used
    # ProFightDBScraper while wrestlebot.sources.profightdb is a separate
    # from-scratch implementation with its own Redis-backed rate limit, so two
    # schedules running together could not see each other's traffic.
    #
    # The task functions themselves are kept. They are still reachable by hand
    # and by the shared scraper classes, only the autonomous schedule is gone.
    # ==========================================================================
    "get-scraper-stats": {
        "task": "owdb_django.owdbapp.tasks.get_scraper_stats",
        "schedule": 3600.0,  # Every hour
    },
    # ==========================================================================
    # API tasks - movies, games, books, podcasts
    # ==========================================================================
    "fetch-tmdb-specials": {
        "task": "owdb_django.owdbapp.tasks.fetch_tmdb_specials",
        "schedule": 21600.0,  # Every 6 hours (was 12)
        "args": (30,),
    },
    "fetch-rawg-videogames": {
        "task": "owdb_django.owdbapp.tasks.fetch_rawg_videogames",
        "schedule": 86400.0,  # Every 24 hours (limited monthly quota)
        "args": (30,),
    },
    "fetch-openlibrary-books": {
        "task": "owdb_django.owdbapp.tasks.fetch_openlibrary_books",
        "schedule": 21600.0,  # Every 6 hours (was 12)
        "args": (30,),
    },
    "fetch-googlebooks-books": {
        "task": "owdb_django.owdbapp.tasks.fetch_googlebooks_books",
        "schedule": 86400.0,  # Every 24 hours (daily quota)
        "args": (20,),
    },
    "fetch-itunes-podcasts": {
        "task": "owdb_django.owdbapp.tasks.fetch_itunes_podcasts",
        "schedule": 21600.0,  # Every 6 hours (was 12)
        "args": (30,),
    },
    "fetch-podcastindex-podcasts": {
        "task": "owdb_django.owdbapp.tasks.fetch_podcastindex_podcasts",
        "schedule": 21600.0,  # Every 6 hours (was 12)
        "args": (30,),
    },
    # ==========================================================================
    # Legacy Commons image fetch RETIRED 2026-09-10, same decision.
    # wrestlebot/sources/commons.py has its own rate-limited, license-gated,
    # provenance-tracked image pipeline doing the same job, and running both
    # meant two uncoordinated fetchers against Wikimedia Commons.
    #
    # Removed: fetch-{wrestler,promotion,venue,title,event}-images.
    # WrestleBot's wb_image_sweep owns this now.
    # ==========================================================================
    # ==========================================================================
    # WrestleBot v3 — accuracy-first autonomous pipeline
    # Single cycle: discover -> fetch -> extract -> persist -> generate -> verify
    # Self-correcting on rejections; no human supervision needed.
    # ==========================================================================
    # Legacy `wrestlebot_cycle` retired 2026-05 — Good Ol' JR now owns its
    # entire job, with the accuracy contract gate the legacy path lacked.
    # Keeping the entry commented for one more release cycle in case we
    # need to roll back; will delete next pass.
    # 'wrestlebot-cycle': {
    #     'task': 'owdb_django.wrestlebot.tasks.wrestlebot_cycle',
    #     'schedule': 600.0,
    # },
    # Good Ol' JR — Jim Ross — building the most comprehensive wrestling
    # database ever assembled. Sonnet 4.6 · ~25-30 tool calls per session.
    "wrestlebot-jr-agent": {
        "task": "owdb_django.wrestlebot.tasks.jr_agent_cycle",
        "schedule": 1800.0,  # Every 30 minutes
    },
    # Earl Hebner — accuracy auditor + rule improver. 100% accuracy first.
    # Opus 4.5 for the deeper "rule-wrong vs data-wrong" reasoning; runs
    # less often because audit work is cheap to backlog.
    "wrestlebot-earl-agent": {
        "task": "owdb_django.wrestlebot.tasks.earl_agent_cycle",
        "schedule": 6 * 3600.0,  # Every 6 hours
    },
    # Al Snow — interlinking + graph improvement. The training-coach
    # mentality: rotates through the roster, makes every entry better.
    "wrestlebot-al-agent": {
        "task": "owdb_django.wrestlebot.tasks.al_agent_cycle",
        "schedule": 1800.0,  # Every 30 minutes
    },
    # ==========================================================================
    # TV Episode Tracking - TMDB is source of truth for episodes
    # Episodes are the backbone for linking all other data
    # ==========================================================================
    "poll-tv-episodes": {
        "task": "owdb_django.owdbapp.tasks.poll_tv_episodes",
        "schedule": 900.0,  # Every 15 minutes
    },
    "enrich-tv-episodes": {
        "task": "owdb_django.owdbapp.tasks.enrich_tv_episodes",
        "schedule": 1800.0,  # Every 30 minutes - add match data to episodes
        "args": (20,),  # batch size
    },
    "backfill-tv-episodes": {
        "task": "owdb_django.owdbapp.tasks.scheduled_backfill_tv_episodes",
        "schedule": 86400.0,  # Daily - fill historical gaps
    },
}

# =============================================================================
# Scraper & API Configuration
# =============================================================================

SCRAPER_CONFIG = {
    # Global settings
    "enabled": os.getenv("SCRAPER_ENABLED", "true").lower() == "true",
    "user_agent": "OWDBBot/1.0 (+https://wrestlingdb.org/about/bot)",
    # Wikipedia settings
    "wikipedia": {
        "enabled": True,
        "requests_per_minute": 30,
        "requests_per_hour": 500,
        "requests_per_day": 5000,
    },
    # Cagematch settings (more conservative - fan-run site)
    "cagematch": {
        "enabled": True,
        "requests_per_minute": 5,
        "requests_per_hour": 60,
        "requests_per_day": 500,
    },
    # ProFightDB settings
    "profightdb": {
        "enabled": True,
        "requests_per_minute": 5,
        "requests_per_hour": 60,
        "requests_per_day": 500,
    },
}

# IndexNow key. Public by design: the site serves it at /<key>.txt so Bing and
# other IndexNow engines can verify ownership. Unset means no key file is served.
INDEXNOW_KEY = os.getenv("INDEXNOW_KEY", "")

# API Keys (set via environment variables)
TMDB_API_KEY = os.getenv("TMDB_API_KEY")
RAWG_API_KEY = os.getenv("RAWG_API_KEY")
IGDB_CLIENT_ID = os.getenv("IGDB_CLIENT_ID")
IGDB_CLIENT_SECRET = os.getenv("IGDB_CLIENT_SECRET")
GOOGLE_BOOKS_API_KEY = os.getenv("GOOGLE_BOOKS_API_KEY")
PODCAST_INDEX_API_KEY = os.getenv("PODCAST_INDEX_API_KEY")
PODCAST_INDEX_API_SECRET = os.getenv("PODCAST_INDEX_API_SECRET")
LISTEN_NOTES_API_KEY = os.getenv("LISTEN_NOTES_API_KEY")

# =============================================================================
# Password Validation
# =============================================================================

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 8},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# =============================================================================
# Internationalization
# =============================================================================

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# =============================================================================
# Static Files
# =============================================================================

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "static_collected"

# Use WhiteNoise for serving static files efficiently
STATICFILES_STORAGE = "whitenoise.storage.CompressedManifestStaticFilesStorage"

# =============================================================================
# Media Files & Cloudflare R2 Storage
# =============================================================================
# R2 is used for storing cached images (from Wikimedia Commons) and user uploads.
# Images are served via the custom domain images.wrestlingdb.org with Cloudflare CDN.

# Check if R2 is configured
R2_ACCESS_KEY_ID = os.getenv("R2_ACCESS_KEY_ID")
R2_SECRET_ACCESS_KEY = os.getenv("R2_SECRET_ACCESS_KEY")
R2_BUCKET_NAME = os.getenv("R2_BUCKET_NAME", "owdb-images")
R2_ACCOUNT_ID = os.getenv("R2_ACCOUNT_ID", "ab3678edc12d723ab959fb449b095bc6")
R2_CUSTOM_DOMAIN = os.getenv("R2_CUSTOM_DOMAIN", "images.wrestlingdb.org")

if R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY:
    # Use R2 for media storage
    STORAGES = {
        "default": {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": {
                "access_key": R2_ACCESS_KEY_ID,
                "secret_key": R2_SECRET_ACCESS_KEY,
                "bucket_name": R2_BUCKET_NAME,
                "endpoint_url": f"https://{R2_ACCOUNT_ID}.r2.cloudflarestorage.com",
                "custom_domain": R2_CUSTOM_DOMAIN,
                "default_acl": None,  # R2 doesn't use ACLs
                "querystring_auth": False,  # Public bucket via custom domain
                "file_overwrite": True,
                "object_parameters": {
                    "CacheControl": "max-age=31536000",  # 1 year cache
                },
            },
        },
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
        },
    }
    MEDIA_URL = f"https://{R2_CUSTOM_DOMAIN}/"
else:
    # Fallback to local storage if R2 not configured
    MEDIA_URL = "/media/"
    MEDIA_ROOT = BASE_DIR / "media"

# =============================================================================
# Default Field Type
# =============================================================================

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# =============================================================================
# Authentication
# =============================================================================

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "index"
LOGOUT_REDIRECT_URL = "index"

# =============================================================================
# Email Configuration
# =============================================================================

# Email backend - use SMTP for production
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "true").lower() == "true"
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "OWDB <noreply@wrestlingdb.org>")

# Email verification settings
ACCOUNT_EMAIL_REQUIRED = True
ACCOUNT_EMAIL_VERIFICATION = "mandatory"
EMAIL_VERIFICATION_TOKEN_EXPIRY_HOURS = 24

# =============================================================================
# Error Notifications (500 errors sent to admins)
# =============================================================================

# Admins receive email notifications for 500 errors. Comma-separated list in
# ADMIN_EMAILS. Unset means no admin mail, which is the right default for dev.
ADMINS = [
    ("Admin", addr.strip()) for addr in os.getenv("ADMIN_EMAILS", "").split(",") if addr.strip()
]

# Server email (From address for error emails)
SERVER_EMAIL = os.getenv("SERVER_EMAIL", "errors@wrestlingdb.org")

# The admin error email carries a full settings dump. Django's stock filter
# redacts by setting NAME, which misses a password embedded in a connection
# string's VALUE — and REDIS_URL feeds CACHES, CELERY_BROKER_URL and
# CELERY_RESULT_BACKEND here. This subclass redacts by value as well. See
# error_reporting.py and ROS-3694.
DEFAULT_EXCEPTION_REPORTER_FILTER = "owdb_django.error_reporting.CredentialSafeReporterFilter"

# =============================================================================
# Logging
# =============================================================================

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{levelname} {asctime} {module} {process:d} {thread:d} {message}",
            "style": "{",
        },
        "simple": {
            "format": "{levelname} {message}",
            "style": "{",
        },
    },
    "filters": {
        "require_debug_false": {
            "()": "django.utils.log.RequireDebugFalse",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "simple",
        },
        "mail_admins": {
            "level": "ERROR",
            "filters": ["require_debug_false"],
            # Django's handler with fail_silently=False plus a logged failure,
            # so broken SMTP shows up in Sentry. See admin_email_handler.py.
            "class": "owdb_django.admin_email_handler.LoggedAdminEmailHandler",
            "include_html": True,
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO",
    },
    "loggers": {
        "django": {
            "handlers": ["console"],
            "level": os.getenv("DJANGO_LOG_LEVEL", "INFO"),
            "propagate": False,
        },
        "django.request": {
            "handlers": ["mail_admins", "console"],
            "level": "ERROR",
            "propagate": False,
        },
        "celery": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        # A failed admin error mail (admin_email_handler.py). Console only and
        # no propagation, so it can never feed back into mail_admins. Sentry's
        # logging integration still reports it as an event.
        "owdb_django.admin_email_handler": {
            "handlers": ["console"],
            "level": "ERROR",
            "propagate": False,
        },
        # Why a Sentry envelope was lost (sentry_transport.py). Console only,
        # and settings.py keeps it out of Sentry itself.
        "owdb_django.sentry_transport": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
    },
}


# =============================================================================
# Django REST Framework Settings
# =============================================================================
# DEFAULT_AUTHENTICATION_CLASSES / DEFAULT_PERMISSION_CLASSES below are the
# site-wide fallback. The v1 API's own views (owdb_django/owdbapp/api/views.py
# PublicReadOnlyViewSet) explicitly override both — AllowAny + a single
# ApiKeyAuthentication — so browsing needs no login and TokenAuthentication /
# SessionAuthentication never apply to /api/ routes. Nothing else in the repo
# uses DRF yet, so these two defaults have no other effect today; they're
# left in place rather than relaxed globally so a future authenticated-only
# DRF view doesn't inherit "allow anyone" by accident.

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.TokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 100,
    "DEFAULT_THROTTLE_CLASSES": [
        "owdb_django.owdbapp.api.throttling.ClientIPAnonRateThrottle",
        "owdb_django.owdbapp.api.throttling.APIKeyRateThrottle",
    ],
    # The three tiers published in README.md → API → Rate Limits, and the
    # only real numbers now — previously "user" here was 10000/hour (the
    # right number for *paid*, wrongly applied to every authenticated
    # request) with no "paid" tier at all, and nothing was actually wired
    # to a URL to enforce either. See also APIKey.rate_limit /
    # check_rate_limit() in models.py, fixed to agree with these same two
    # non-anon numbers.
    "DEFAULT_THROTTLE_RATES": {
        "anon": "100/hour",  # no API key — ClientIPAnonRateThrottle
        "user": "1000/hour",  # valid key, is_paid=False — APIKeyRateThrottle
        "paid": "10000/hour",  # valid key, is_paid=True — APIKeyRateThrottle
    },
}


# =============================================================================
# WrestleBot 2.0 Configuration
# =============================================================================
# Autonomous data enhancement service settings.
# Most settings can be changed at runtime via the admin panel.

WRESTLEBOT = {
    # Master switch - can be toggled via admin
    "ENABLED": True,
    # Rate limiting
    "MAX_OPERATIONS_PER_HOUR": 50,
    # AI Enhancement (requires ANTHROPIC_API_KEY)
    "AI_ENABLED": bool(os.environ.get("ANTHROPIC_API_KEY")),
    "AI_MAX_CALLS_PER_DAY": 100,
    # Priority entities (in order of importance)
    "PRIORITY_ENTITIES": ["wrestler", "event", "promotion"],
    # Completeness threshold - entities below this score get enriched
    "MIN_COMPLETENESS_SCORE": 40,
    # Batch sizes for each operation type
    "DISCOVERY_BATCH_SIZE": 5,
    "ENRICHMENT_BATCH_SIZE": 10,
    "IMAGE_BATCH_SIZE": 10,
    # Pause between operations (milliseconds)
    "PAUSE_BETWEEN_OPERATIONS_MS": 500,
}


# =============================================================================
# SENTRY — error + performance monitoring
# =============================================================================
# Interactive and one-off sessions do not report.
#
# Four of the six "new issues" in the Jul 25–Aug 1 weekly digest were not
# production faults. Two of them — an `AttributeError: 'VideoGame' object has no
# attribute 'title'` and a `ModuleNotFoundError: No module named 'owdbapp'` —
# were an operator fat-fingering an import inside `manage.py shell` on a
# throwaway verification container, which reported into the production project
# and inflated the report (ROS-1409, ROS-1411). A typo at a REPL is not a fault
# of the running site, and it should never page anyone.
#
# The same mistake reaches here three ways: at a `manage.py shell` prompt, as a
# `python -c` one-liner, and as a script file in a scratch directory (ROS-4037,
# ported by ROS-4038). All three are an operator at a keyboard; none is a fault
# of the running site.
#
# This is a denylist, not an allowlist, on purpose. "Only report from processes
# I recognise as servers" silences anything it fails to predict — a new worker,
# a cron entry, a different WSGI server — and quietly losing production errors
# is much the worse failure. Anything not named below still reports.
NON_REPORTING_COMMANDS = frozenset({"shell", "dbshell", "test"})

# argv[0] for these; a management command is only a management command when it
# was invoked as one. Guarding on argv[1] alone would match `gunicorn test ...`
# or any other process that happens to take a matching first argument.
_MANAGEMENT_ENTRYPOINTS = frozenset({"manage.py", "django-admin", "django-admin.py"})

# World-writable scratch directories. Nothing this site runs lives in one: the
# code is baked into the image at /app, and the container's own boot steps and
# compose commands all name absolute paths under /app. A Python *file* executed
# from here is a hand-written one-off by construction.
#
# Resolved through realpath so a symlinked /tmp still matches, and compared with
# a trailing separator so a sibling like /tmpfiles/app.py does not.
_SCRATCH_DIR_PREFIXES = tuple(
    os.path.realpath(_d).rstrip(os.sep) + os.sep for _d in ("/tmp", "/var/tmp", "/dev/shm")
)


def _is_scratch_script(argv0):
    """True when argv[0] names a file inside a scratch directory.

    Empty input is never a scratch script: `realpath("")` returns the cwd,
    which would disable telemetry for an embedded interpreter started from
    /tmp. `is_non_reporting_process` checks the empty-argv cases first for the
    same reason.
    """
    if not argv0:
        return False
    try:
        resolved = os.path.realpath(argv0)
    except (OSError, ValueError):
        return False
    # The resolved path must actually be a file. A bare console-script name
    # like `gunicorn` or `celery` has no separator, so realpath() resolves it
    # against the cwd — and a service whose cwd happens to be a scratch
    # directory would otherwise be classified as a one-off and lose
    # production telemetry, which is the failure this guard exists to avoid.
    # An interpreter can only execute a script that exists, so requiring that
    # costs nothing and removes the whole class of false positives.
    return resolved.startswith(_SCRATCH_DIR_PREFIXES) and os.path.isfile(resolved)


def is_non_reporting_process(argv):
    """True when argv is an interactive/one-off session rather than a service.

    Deliberately narrow. `gunicorn`, `celery`, and the `migrate` /
    `collectstatic` steps the container runs before handing off to gunicorn all
    fall through to reporting.
    """
    if not argv:
        return False
    # `python -c "…"`: an operator running a one-liner, and the shape this
    # repo's own settings probes use (owdbapp/tests/test_production_settings.py).
    # Note the bare REPL (argv[0] == "") is *not* matched — embedded
    # interpreters such as mod_wsgi also leave argv[0] empty, and mistaking a
    # web server for a REPL would silence production.
    if argv[0] == "-c":
        return True
    if os.path.basename(argv[0]) in _MANAGEMENT_ENTRYPOINTS:
        # Note this returns either way, so a management command run out of a
        # scratch checkout never reaches the scratch-script rule below. That
        # exemption is deliberate: CI and every throwaway clone put a checkout
        # in a scratch directory, and a management command is an unattended
        # entrypoint wherever it is run from. `manage.py shell` out of such a
        # clone is still caught by the denylist on this line.
        return len(argv) > 1 and argv[1] in NON_REPORTING_COMMANDS
    # The same one-off written to a file and run as `python /tmp/whatever.py`.
    # argv[0] is then a real path, so neither case above sees it. ROS-4037 was
    # exactly this on hsa-tracker: an agent's /tmp/brian-ROS-4036-ledger.py
    # filtered a model on a field that does not exist, and the FieldError
    # opened a high-priority production alert — two events, zero users, and
    # nothing wrong with the running site. Ported here by ROS-4038, because
    # the same script would have paged this project identically.
    return _is_scratch_script(argv[0])


SENTRY_ENABLED = not is_non_reporting_process(sys.argv)

if SENTRY_ENABLED:
    try:
        # sentry-sdk 3: data_collection, logging events, and the logged
        # transport all live in sentry_setup.py.
        from owdb_django.sentry_setup import init_sentry

        init_sentry(os.getenv("SENTRY_DSN"), environment=APP_ENV)
    except ImportError:
        # sentry-sdk not installed — silently skip
        pass
