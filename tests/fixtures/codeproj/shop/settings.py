"""Settings of the sample project."""

SECRET_KEY = "not-a-real-secret"
DEBUG = True
INSTALLED_APPS = ["django.contrib.auth", "blog"]
ROOT_URLCONF = "shop.urls"
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": "db.sqlite3"}}
