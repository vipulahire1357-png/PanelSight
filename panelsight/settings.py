import os
import secrets
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=False)

def local_secret():
    value = os.environ.get("DJANGO_SECRET_KEY")
    if value:
        return value
    path = BASE_DIR / ".local-secret"
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        value = secrets.token_urlsafe(64)
        try:
            with path.open("x", encoding="utf-8") as stream:
                stream.write(value)
        except FileExistsError:
            return path.read_text(encoding="utf-8").strip()
        return value

SECRET_KEY = local_secret()
DEBUG = os.environ.get("PANEL_LAN_MODE") != "1"
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("PANEL_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1],testserver").split(",") if h.strip()]
INSTALLED_APPS = ["django.contrib.staticfiles", "webapp"]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "panelsight.urls"
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "DIRS": [], "APP_DIRS": True,
              "OPTIONS": {"context_processors": ["django.template.context_processors.request", "django.template.context_processors.csrf"]}}]
WSGI_APPLICATION = "panelsight.wsgi.application"
ASGI_APPLICATION = "panelsight.asgi.application"
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": os.environ.get("PANEL_DB_PATH", BASE_DIR / "db.sqlite3"), "OPTIONS": {"timeout": 30}}}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
STATIC_URL = "/static/"
MEDIA_ROOT = Path(os.environ.get("PANEL_MEDIA_ROOT", BASE_DIR / "media"))
DATA_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FILES = 1
CSRF_TRUSTED_ORIGINS = [v.strip() for v in os.environ.get("PANEL_CSRF_TRUSTED_ORIGINS", "").split(",") if v.strip()]
USE_TZ = True
TIME_ZONE = "UTC"

