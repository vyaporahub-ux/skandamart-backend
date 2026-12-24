"""
Settings for the SkandaMart backend.

Everything secret or different between computers comes from the .env file.
See .env.example for what each value means.
"""
from email.utils import parseaddr
import re
from pathlib import Path

import environ
from botocore.config import Config
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / '.env')

DEBUG = env.bool('DEBUG', False)
SECRET_KEY = env('SECRET_KEY')
ALLOWED_HOSTS = env.list('ALLOWED_HOSTS', default=['*'] if DEBUG else [])
CSRF_TRUSTED_ORIGINS = env.list('CSRF_TRUSTED_ORIGINS', default=[])

INSTALLED_APPS = [
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'whitenoise.runserver_nostatic',
    'daphne',  # lets runserver answer WebSockets. It must come before staticfiles.
    'django.contrib.staticfiles',
    'django.contrib.humanize',
    'channels',
    'rest_framework',
    'drf_spectacular',
    'accounts',
    'catalog',
    'blog',
    'orders',
    'notifications',
    'support',
    'api',
    'panel',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.middleware.gzip.GZipMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'skandamart.urls'
WSGI_APPLICATION = 'skandamart.wsgi.application'
ASGI_APPLICATION = 'skandamart.asgi.application'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

# --- Data -------------------------------------------------------------------

# DATABASE_URL comes first, then the MYSQL_ values, then a SQLite file.
if env('DATABASE_URL', default=''):
    DATABASES = {'default': env.db('DATABASE_URL')}
elif env('MYSQL_DATABASE', default=''):
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.mysql',
            'NAME': env('MYSQL_DATABASE'),
            'USER': env('MYSQL_USER', default='root'),
            'PASSWORD': env('MYSQL_PASSWORD', default=''),
            'HOST': env('MYSQL_HOST', default='127.0.0.1'),
            'PORT': env('MYSQL_PORT', default='3306'),
        },
    }
else:
    DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': BASE_DIR / 'skandamart.sqlite3'}}

engine = DATABASES['default']['ENGINE'].rsplit('.', 1)[-1]
if engine == 'sqlite3':
    DATABASES['default']['OPTIONS'] = {'timeout': 20, 'transaction_mode': 'IMMEDIATE'}
else:
    DATABASES['default'].update(CONN_MAX_AGE=60, CONN_HEALTH_CHECKS=True)
if engine == 'mysql':
    import pymysql

    pymysql.install_as_MySQLdb()  # Django then uses PyMySQL, which needs no compiler to install
    DATABASES['default']['OPTIONS'] = {'charset': 'utf8mb4', 'init_command': "SET sql_mode='STRICT_TRANS_TABLES'"}
    DATABASES['default']['TEST'] = {'CHARSET': 'utf8mb4'}
    # MySQL can't hold the "one default address" rule. Address.save() keeps it instead.
    SILENCED_SYSTEM_CHECKS = ['models.W036']

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

REDIS_URL = env('REDIS_URL', default='')
if REDIS_URL:
    CACHES = {'default': {'BACKEND': 'django.core.cache.backends.redis.RedisCache', 'LOCATION': REDIS_URL}}
    CHANNEL_LAYERS = {'default': {'BACKEND': 'channels_redis.core.RedisChannelLayer', 'CONFIG': {'hosts': [REDIS_URL], 'prefix': 'skandamart-chat'}}}
else:
    # Carries chat messages inside one server process. More than one needs Redis.
    CHANNEL_LAYERS = {'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}}

# --- People -----------------------------------------------------------------

AUTH_USER_MODEL = 'accounts.User'
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 10}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]
LOGIN_URL = 'panel:login'
# Sessions are used only by the admin panel. Shoppers have their own tokens.
SESSION_COOKIE_NAME = 'sm_admin'
SESSION_COOKIE_AGE = 12 * 60 * 60
SESSION_COOKIE_PATH = '/admin'
# A login lasts this long after the customer last used the shop, and never longer than a year.
CUSTOMER_TOKEN_DAYS = 30
CUSTOMER_TOKEN_MOST_DAYS = 365
CUSTOMER_COOKIE = 'sm_session'
# Set to 1 only when a proxy that you control adds X-Forwarded-For.
TRUST_PROXY = env.bool('TRUST_PROXY', False)

# Limits on login attempts and on how often a code can be sent. Off while DEBUG is on, so testing is easy.
RATE_LIMITS = env.bool('RATE_LIMITS', not DEBUG)

# Each phone number gets at most 5 codes an hour. One internet address may ask for more, because everyone on
# the website arrives through Vercel's addresses, and mobile networks share theirs too.
CODES_FROM_ONE_ADDRESS = env.int('CODES_FROM_ONE_ADDRESS', 200)

# Fills in the town when a customer shares their location. The free OpenStreetMap service suits a small shop.
# For a busy one, set the address of a paid service that works like Nominatim. Leave it empty to turn this off.
PLACES_URL = env('PLACES_URL', default='https://nominatim.openstreetmap.org/reverse')

# The pictures of the maps in the admin panel. The free OpenStreetMap service suits a small team.
MAP_TILES_URL = env('MAP_TILES_URL', default='https://tile.openstreetmap.org/{z}/{x}/{y}.png')

# --- Test login for reviewers ---------------------------------------------
# Google Play and Razorpay test the shop, but can't get our WhatsApp codes. This one number logs in with a fixed code.
# It gets no messages, and its orders are marked as samples. Leave both empty when nobody is reviewing the shop.
REVIEW_PHONE = env('REVIEW_PHONE', default='').strip()
REVIEW_CODE = env('REVIEW_CODE', default='').strip()
if (REVIEW_PHONE or REVIEW_CODE) and not (re.fullmatch(r'[6-9][0-9]{9}', REVIEW_PHONE) and re.fullmatch(r'[0-9]{6}', REVIEW_CODE)):
    raise ImproperlyConfigured('For the test login, set REVIEW_PHONE to 10 digits and REVIEW_CODE to 6 digits, or leave both empty.')

# --- Language and time ------------------------------------------------------

LANGUAGE_CODE = 'en-in'
TIME_ZONE = 'Asia/Kolkata'
USE_I18N = True
USE_TZ = True

# --- Files ------------------------------------------------------------------

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

R2_BUCKET = env('R2_BUCKET', default='').strip()
# Cloudflare shows this address with https:// in front, and people copy it that way.
R2_PUBLIC_DOMAIN = env('R2_PUBLIC_DOMAIN', default='').strip().removeprefix('https://').removeprefix('http://').strip('/')
if R2_BUCKET:
    if not R2_PUBLIC_DOMAIN:
        raise ImproperlyConfigured('Set R2_PUBLIC_DOMAIN in .env to the public address of your R2 bucket. Without it, nobody can see the pictures.')
    MEDIA_STORAGE = {
        'BACKEND': 'catalog.storage.R2Storage',
        'OPTIONS': {
            'bucket_name': R2_BUCKET,
            'endpoint_url': f'https://{env("R2_ACCOUNT_ID")}.r2.cloudflarestorage.com',
            'access_key': env('R2_ACCESS_KEY_ID'),
            'secret_key': env('R2_SECRET_ACCESS_KEY'),
            'region_name': 'auto',
            'custom_domain': R2_PUBLIC_DOMAIN,
            'querystring_auth': False,
            'file_overwrite': False,
            'default_acl': None,
            'object_parameters': {'CacheControl': 'public, max-age=31536000, immutable'},
            # R2 does not accept the extra checksums that newer boto3 versions send.
            'client_config': Config(
                signature_version='s3v4',
                connect_timeout=10,
                read_timeout=30,
                retries={'max_attempts': 2},
                request_checksum_calculation='when_required',
                response_checksum_validation='when_required',
            ),
        },
    }
else:
    MEDIA_STORAGE = {'BACKEND': 'django.core.files.storage.FileSystemStorage'}

STORAGES = {
    'default': MEDIA_STORAGE,
    'staticfiles': {
        'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage' if DEBUG
        else 'whitenoise.storage.CompressedManifestStaticFilesStorage'
    },
}

# --- Email: login codes for the admin panel ---------------------------------

EMAIL_HOST_NAME = env('EMAIL_HOST', default='')
if EMAIL_HOST_NAME:
    EMAIL_BACKEND = 'notifications.mail.SystemTrustEmailBackend'
    EMAIL_HOST = EMAIL_HOST_NAME
    EMAIL_PORT = env.int('EMAIL_PORT', 587)
    EMAIL_HOST_USER = env('EMAIL_USER', default='')
    EMAIL_HOST_PASSWORD = env('EMAIL_PASSWORD', default='')
    EMAIL_USE_TLS = True
    EMAIL_TIMEOUT = 10
else:
    EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'
DEFAULT_FROM_EMAIL = env('EMAIL_FROM', default='SkandaMart <admin@localhost>')
if '@' not in parseaddr(DEFAULT_FROM_EMAIL)[1] or ' ' in parseaddr(DEFAULT_FROM_EMAIL)[1]:
    raise ImproperlyConfigured('Write EMAIL_FROM in .env with angle brackets, like this: SkandaMart <info@example.in>')

# --- WhatsApp, through Fast2SMS ---------------------------------------------

FAST2SMS_API_KEY = env('FAST2SMS_API_KEY', default='').strip()
# Fast2SMS sends this back with each delivery report, which proves the report is real.
FAST2SMS_WEBHOOK_SECRET = env('FAST2SMS_WEBHOOK_SECRET', default='').strip()
WHATSAPP = {
    'PHONE_NUMBER_ID': env('WHATSAPP_PHONE_NUMBER_ID', default='').strip(),
    'API_VERSION': env('FAST2SMS_WHATSAPP_VERSION', default='v26.0'),
    'LANGUAGE': env('WHATSAPP_TEMPLATE_LANG', default='en_US'),
    'TEMPLATES': {
        'login_code': env('WHATSAPP_TEMPLATE_OTP', default=''),
        'order_placed': env('WHATSAPP_TEMPLATE_ORDER_PLACED', default=''),
        'order_shipped': env('WHATSAPP_TEMPLATE_ORDER_SHIPPED', default=''),
        'order_delivered': env('WHATSAPP_TEMPLATE_ORDER_DELIVERED', default=''),
        'order_cancelled': env('WHATSAPP_TEMPLATE_ORDER_CANCELLED', default=''),
    },
}
WHATSAPP_LIVE = bool(FAST2SMS_API_KEY and WHATSAPP['PHONE_NUMBER_ID'])
# WhatsApp updates, emails and app notifications are sent from a background thread, so shoppers never wait for them.
WHATSAPP_IN_BACKGROUND = env.bool('WHATSAPP_IN_BACKGROUND', True)

# --- Notifications in the mobile app, through Firebase ----------------------

# The service account key from Firebase: the path of the file, or the text inside it.
# Without it, app notifications are only written to the log.
FIREBASE_CREDENTIALS = env('FIREBASE_CREDENTIALS', default='').strip()

# --- Razorpay ---------------------------------------------------------------

RAZORPAY_KEY_ID = env('RAZORPAY_KEY_ID', default='')
RAZORPAY_KEY_SECRET = env('RAZORPAY_KEY_SECRET', default='')
RAZORPAY_WEBHOOK_SECRET = env('RAZORPAY_WEBHOOK_SECRET', default='')
# Unpaid online orders hold their stock for this long.
PAYMENT_WINDOW_MINUTES = env.int('PAYMENT_WINDOW_MINUTES', 30)
# The mobile app's address for coming back after payment.
APP_SCHEME = env('APP_SCHEME', default='skandamartapp')

# The address customers use, for links in emails and for the QR code on parcels.
SITE_URL = env('SITE_URL', default='http://localhost:5173').rstrip('/')
# The folder that "npm run build" makes. Product, category and blog pages are filled in from its index.html.
WEB_DIST = env('WEB_DIST', default=str(BASE_DIR.parent.parent / 'skandamart-web' / 'dist'))
BLOG_DESCRIPTION = 'Buying guides, tips and news from SkandaMart.'

# --- API --------------------------------------------------------------------

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': ['accounts.authentication.CustomerTokenAuthentication'],
    'DEFAULT_PERMISSION_CLASSES': ['rest_framework.permissions.IsAuthenticated'],
    # JSON only: another website cannot send it with a plain form.
    'DEFAULT_PARSER_CLASSES': ['rest_framework.parsers.JSONParser'],
    'DEFAULT_RENDERER_CLASSES': ['rest_framework.renderers.JSONRenderer'],
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    'EXCEPTION_HANDLER': 'api.errors.handle_error',
    'DEFAULT_PAGINATION_CLASS': 'api.pagination.Pages',
    'PAGE_SIZE': 20,
}
SPECTACULAR_SETTINGS = {
    'TITLE': 'SkandaMart API',
    'DESCRIPTION': 'Used by the SkandaMart website and mobile app.',
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
}

# --- Security, when live ----------------------------------------------------

DATA_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024
X_FRAME_OPTIONS = 'DENY'
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https') if TRUST_PROXY else None
    SECURE_SSL_REDIRECT = env.bool('SECURE_SSL_REDIRECT', True)
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = env.int('SECURE_HSTS_SECONDS', 0)
    if not WHATSAPP_LIVE or not WHATSAPP['TEMPLATES']['login_code']:
        raise ImproperlyConfigured('Set FAST2SMS_API_KEY and the WhatsApp values before going live. Shoppers cannot log in without them.')
    if not EMAIL_HOST_NAME:
        raise ImproperlyConfigured('Set the EMAIL values before going live. Admins get their login codes by email.')

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {'plain': {'format': '%(asctime)s %(levelname)s %(name)s: %(message)s'}},
    'handlers': {'console': {'class': 'logging.StreamHandler', 'formatter': 'plain'}},
    'loggers': {'skandamart': {'handlers': ['console'], 'level': 'INFO'}},
}
