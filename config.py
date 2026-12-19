import os
from datetime import timedelta
from secrets import token_hex

SECRET_KEY = os.environ.get("SECRET_KEY") or token_hex(32)
SESSION_COOKIE_SAMESITE = "Lax"
PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL") or "sqlite:///app.db"
MAX_CONTENT_LENGTH = 5 * 1024 * 1024
MAX_FORM_MEMORY_SIZE = MAX_CONTENT_LENGTH
APIKEY = os.environ.get("ai_apikey", "")
MODEL = os.environ.get("model") or "gemini-3.5-flash-lite"
