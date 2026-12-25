"""Application configuration for Smart QR Attendance."""
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DATABASE = BASE_DIR / "database" / "attendance.db"

def load_or_create_secret_key() -> str:
    """Use an environment secret or create a persistent random local key.

    The generated key is stored in a private project file so QR signatures and
    sessions remain valid across restarts without asking a beginner to edit .env.
    Production deployments should still provide SECRET_KEY via environment.
    """
    configured = os.getenv("SECRET_KEY", "").strip()
    if configured:
        return configured
    key_file = BASE_DIR / ".secret_key"
    try:
        existing = key_file.read_text(encoding="utf-8").strip()
        if len(existing) >= 32:
            return existing
    except OSError:
        pass
    generated = secrets.token_urlsafe(48)
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        fd = os.open(key_file, flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(generated + "\n")
        return generated
    except FileExistsError:
        # Another process may have created the key at the same time.
        try:
            return key_file.read_text(encoding="utf-8").strip()
        except OSError:
            return generated
    except OSError:
        # Read-only project directories can still run, but this key will rotate
        # on restart. The README explains how to set SECRET_KEY for deployment.
        return generated
# Earlier project versions sometimes used this misspelled filename in the root.
# Reuse it when present so old records are not silently abandoned.
for legacy_candidate in (BASE_DIR / "attendence.db", BASE_DIR / "attendance.db", BASE_DIR / "database" / "attendence.db"):
    if legacy_candidate.exists():
        DEFAULT_DATABASE = legacy_candidate
        break

class Config:
    SECRET_KEY = load_or_create_secret_key()
    APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
    OTP_DELIVERY_MODE = os.getenv("OTP_DELIVERY_MODE", "auto").strip().lower()
    DATABASE = os.getenv("DATABASE_PATH", str(DEFAULT_DATABASE))
    SMTP_HOST = os.getenv("SMTP_HOST", "")
    SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
    SMTP_EMAIL = os.getenv("SMTP_EMAIL", "")
    SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
    SMTP_USE_TLS = os.getenv("SMTP_USE_TLS", "true").lower() == "true"
    OTP_MINUTES = 5
    OTP_RESEND_SECONDS = 60
    OTP_MAX_ATTEMPTS = 5
    QR_TOKEN_SECONDS = 15
    MAX_GPS_ACCURACY_METRES = 15
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    # Enable SESSION_COOKIE_SECURE=true when serving the site through HTTPS.
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true"
    PERMANENT_SESSION_LIFETIME_SECONDS = 60 * 60 * 8
