from pathlib import Path
import environ

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / '.env')
GROQ_API_KEY = env('GROQ_API_KEY', default='')

SECRET_KEY = env('SECRET_KEY')
DEBUG = env.bool('DEBUG', default=False)
ALLOWED_HOSTS = env.list('ALLOWED_HOSTS', default=['*'])
AUTH_USER_MODEL = 'accounts.User'

DJANGO_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
]

THIRD_PARTY_APPS = [
    'corsheaders',
    'rest_framework',
    'rest_framework_simplejwt',
    'drf_spectacular',
]

LOCAL_APPS = [
    'apps.accounts',
    'apps.services',
    'apps.schedules',
    'apps.appointments',
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

DATABASES = {
    'default': env.db('DATABASE_URL')
}

# Política de contraseñas (registro y creación de cuentas desde el módulo de administración).
# Mínimo de 8 caracteres (NIST SP 800-63B y Microsoft Entra ID), con al menos un número, una
# mayúscula y un símbolo (complejidad al estilo de Microsoft Entra ID), y rechazo de claves
# comunes, solo numéricas o parecidas a los datos de la persona.
PASSWORD_MIN_LENGTH = 8
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {'min_length': PASSWORD_MIN_LENGTH},
    },
    {'NAME': 'apps.accounts.validators.PasswordCompositionValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
]

LANGUAGE_CODE = 'es-co'
TIME_ZONE = 'America/Bogota'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

# Detrás de Nginx con HTTPS (producción): confiar en el encabezado del proxy,
# marcar las cookies como seguras y aceptar el origen del sitio en el admin.
CSRF_TRUSTED_ORIGINS = env.list('CSRF_TRUSTED_ORIGINS', default=[])
if env.bool('USE_HTTPS', default=False):
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

CORS_ALLOWED_ORIGINS = env.list(
    'CORS_ALLOWED_ORIGINS',
    default=[
        'http://localhost:5173',
        'http://127.0.0.1:5173',
    ],
)

# En desarrollo, Vite salta a otro puerto (5174, 5175...) si el 5173 está
# ocupado; sin esto el navegador bloquea la petición por CORS y el front
# lo muestra como un error engañoso. Solo aplica con DEBUG=True.
if DEBUG:
    CORS_ALLOWED_ORIGIN_REGEXES = [
        r'^http://(localhost|127\.0\.0\.1|192\.168\.\d{1,3}\.\d{1,3}):\d+$',
    ]

# ==========================================================
# Correo (confirmaciones/recordatorios de citas). Por defecto
# imprime el correo en la consola en vez de enviarlo de verdad,
# para que el proyecto funcione sin credenciales configuradas.
# Para enviar correos reales, define EMAIL_HOST_USER y
# EMAIL_HOST_PASSWORD en el .env (con Gmail, un "app password",
# no la contraseña normal de la cuenta).
# ==========================================================
EMAIL_HOST_USER = env('EMAIL_HOST_USER', default='')
EMAIL_HOST_PASSWORD = env('EMAIL_HOST_PASSWORD', default='')
# Si hay credenciales en el .env, envía correos de verdad por SMTP;
# si no, cae a la consola (se ve el correo en la terminal del server).
_default_email_backend = (
    'django.core.mail.backends.smtp.EmailBackend'
    if EMAIL_HOST_USER
    else 'django.core.mail.backends.console.EmailBackend'
)
EMAIL_BACKEND = env('EMAIL_BACKEND', default=_default_email_backend)
EMAIL_HOST = env('EMAIL_HOST', default='smtp.gmail.com')
EMAIL_PORT = env.int('EMAIL_PORT', default=587)
EMAIL_USE_TLS = env.bool('EMAIL_USE_TLS', default=True)
# Dirección pública del sitio: se usa para los botones de los correos.
SITE_URL = env('SITE_URL', default='http://localhost:5173')
# Si es True, los correos de una cita incluyen el teléfono y el correo de la otra parte
# (cliente y barbero) para que puedan coordinarse. Con False se omiten.
EMAIL_SHARE_CONTACT = env.bool('EMAIL_SHARE_CONTACT', default=True)

DEFAULT_FROM_EMAIL = env(
    'DEFAULT_FROM_EMAIL',
    default='Barbería Cali <no-reply@barberiacali.com>',
)

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
}

SPECTACULAR_SETTINGS = {
    'TITLE': 'Barbershop API',
    'DESCRIPTION': 'API para gestión de citas en barberías',
    'VERSION': '1.0.0',
}

from datetime import timedelta
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(hours=1),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
}