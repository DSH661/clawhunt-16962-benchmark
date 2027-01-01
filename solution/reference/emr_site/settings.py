"""EMR 病历调阅平台 settings（#16962 initial 基线：健康应用配置，连接参数全部可由环境变量覆盖）。"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get("EMR_SECRET_KEY", "dev-only-insecure-emr-key-change-me")
DEBUG = os.environ.get("EMR_DEBUG", "1") == "1"
ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = ["records"]
MIDDLEWARE = ["django.middleware.common.CommonMiddleware"]
ROOT_URLCONF = "emr_site.urls"
WSGI_APPLICATION = "emr_site.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("EMR_DB_NAME", "emr_dev"),
        "USER": os.environ.get("EMR_DB_USER", "postgres"),
        "PASSWORD": os.environ.get("EMR_DB_PASSWORD", ""),
        "HOST": os.environ.get("EMR_DB_HOST", "127.0.0.1"),
        "PORT": os.environ.get("EMR_DB_PORT", "54329"),
        "CONN_MAX_AGE": 0,
        "OPTIONS": {},
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = False
APPEND_SLASH = False
DATA_UPLOAD_MAX_MEMORY_SIZE = 1048576
