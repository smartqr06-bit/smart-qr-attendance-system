"""Smart QR Attendance Management System.

Beginner-friendly Flask application. Database changes are additive: initialization
uses CREATE TABLE IF NOT EXISTS and ALTER TABLE only; it never drops stored data.
"""
from __future__ import annotations

import base64
import csv
import io
import importlib
import math
import getpass
import os
import re
import secrets
import smtplib
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from functools import wraps
from pathlib import Path
from typing import Any

import qrcode


def load_environment_file() -> None:
    """Load simple KEY=VALUE entries from the project .env file.

    This uses only Python's standard library, so the application does not rely
    on an extra dotenv package merely to read local configuration.
    Existing operating-system environment variables always take precedence.
    """
    env_file = Path(__file__).resolve().with_name(".env")
    if not env_file.is_file():
        return

    for raw_line in env_file.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key or not all(char.isalnum() or char == "_" for char in key):
            continue

        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()

        os.environ.setdefault(key, value)


# Load local secrets before importing Config, which reads os.environ.
load_environment_file()

from flask import (Flask, abort, flash, g, jsonify, make_response, redirect,
                   render_template, request, send_file, session, url_for)
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

from config import Config

app = Flask(__name__)
app.config.from_object(Config)
app.permanent_session_lifetime = timedelta(seconds=app.config["PERMANENT_SESSION_LIFETIME_SECONDS"])
Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
Path(app.root_path, "reports").mkdir(parents=True, exist_ok=True)

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

# Development-only mailbox: message bodies are kept in process memory, never
# written as plaintext OTPs to SQLite, files, or application logs.
DEV_EMAIL_OUTBOX: list[dict[str, str]] = []

def local_otp_mailbox_enabled() -> bool:
    mode = app.config.get("OTP_DELIVERY_MODE", "auto")
    smtp_ready = all((app.config.get("SMTP_HOST"), app.config.get("SMTP_EMAIL"), app.config.get("SMTP_PASSWORD")))
    is_development = app.config.get("APP_ENV", "development") not in {"production", "prod"}
    return is_development and (mode == "local" or (mode == "auto" and not smtp_ready))


def get_qr_serializer() -> URLSafeTimedSerializer:
    """Return a serializer only after validating the configured signing key."""
    signing_key = app.config.get("SECRET_KEY")
    if not isinstance(signing_key, (str, bytes)) or not signing_key:
        raise RuntimeError("SECRET_KEY must be configured before QR tokens can be used.")
    return URLSafeTimedSerializer(signing_key, salt="smart-qr-attendance-token-v1")


# -----------------------------------------------------------------------------
# Database and additive migrations
# -----------------------------------------------------------------------------
def get_db() -> sqlite3.Connection:
    if "db" not in g:
        db_path = app.config["DATABASE"]
        g.db = sqlite3.connect(db_path, timeout=15)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        g.db.execute("PRAGMA busy_timeout = 15000")
    return g.db


@app.teardown_appcontext
def close_db(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _ensure_column(db: sqlite3.Connection, table: str, column: str, definition: str):
    names = {row["name"] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in names:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db():
    """Create missing tables and add missing columns without resetting records."""
    db = sqlite3.connect(app.config["DATABASE"], timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            course TEXT NOT NULL DEFAULT '',
            roll_number TEXT NOT NULL UNIQUE,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1,
            email_verified INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS teachers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE,
            password_hash TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS admins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_id TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS subjects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            code TEXT UNIQUE
        );
        CREATE TABLE IF NOT EXISTS classes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE
        );
        CREATE TABLE IF NOT EXISTS attendance_sessions (
            id TEXT PRIMARY KEY,
            teacher_id INTEGER NOT NULL,
            subject_id INTEGER NOT NULL,
            class_id INTEGER NOT NULL,
            started_at TEXT NOT NULL,
            ended_at TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            FOREIGN KEY (teacher_id) REFERENCES teachers(id),
            FOREIGN KEY (subject_id) REFERENCES subjects(id),
            FOREIGN KEY (class_id) REFERENCES classes(id)
        );
        CREATE TABLE IF NOT EXISTS attendance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            student_id INTEGER NOT NULL,
            teacher_id INTEGER NOT NULL,
            subject_id INTEGER NOT NULL,
            class_id INTEGER NOT NULL,
            marked_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Present',
            latitude REAL,
            longitude REAL,
            accuracy_m REAL,
            distance_m REAL,
            location_verified INTEGER NOT NULL DEFAULT 0,
            UNIQUE(session_id, student_id),
            FOREIGN KEY (session_id) REFERENCES attendance_sessions(id),
            FOREIGN KEY (student_id) REFERENCES students(id),
            FOREIGN KEY (teacher_id) REFERENCES teachers(id),
            FOREIGN KEY (subject_id) REFERENCES subjects(id),
            FOREIGN KEY (class_id) REFERENCES classes(id)
        );
        CREATE TABLE IF NOT EXISTS college_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            latitude REAL,
            longitude REAL,
            radius_m REAL NOT NULL DEFAULT 15,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS otp_verifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL,
            purpose TEXT NOT NULL,
            user_id INTEGER,
            otp_hash TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            verified INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            last_sent_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS pending_registrations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            course TEXT NOT NULL,
            roll_number TEXT NOT NULL,
            email TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS rate_limits (
            rate_key TEXT PRIMARY KEY,
            attempts INTEGER NOT NULL,
            window_started_at REAL NOT NULL
        );
        """
    )
    # Additive compatibility for earlier SQLite databases with partial schemas.
    # Existing rows are retained; the app does not DROP or recreate user tables.
    additive = {
        "students": [
            ("name", "TEXT NOT NULL DEFAULT ''"), ("course", "TEXT NOT NULL DEFAULT ''"),
            ("roll_number", "TEXT NOT NULL DEFAULT ''"), ("email", "TEXT NOT NULL DEFAULT ''"),
            ("password_hash", "TEXT NOT NULL DEFAULT ''"),
            ("is_active", "INTEGER NOT NULL DEFAULT 1"),
            ("email_verified", "INTEGER NOT NULL DEFAULT 0"),
            ("created_at", "TEXT NOT NULL DEFAULT ''"),
        ],
        "teachers": [
            ("name", "TEXT NOT NULL DEFAULT ''"), ("email", "TEXT"),
            ("password_hash", "TEXT NOT NULL DEFAULT ''"),
            ("is_active", "INTEGER NOT NULL DEFAULT 1"),
            ("created_at", "TEXT NOT NULL DEFAULT ''"),
        ],
        "attendance": [
            ("session_id", "TEXT"), ("student_id", "INTEGER"), ("teacher_id", "INTEGER"),
            ("subject_id", "INTEGER"), ("class_id", "INTEGER"), ("marked_at", "TEXT"),
            ("status", "TEXT NOT NULL DEFAULT 'Present'"), ("latitude", "REAL"),
            ("longitude", "REAL"), ("accuracy_m", "REAL"), ("distance_m", "REAL"),
            ("location_verified", "INTEGER NOT NULL DEFAULT 0"),
        ],
        "admins": [("admin_id", "TEXT NOT NULL DEFAULT ''"), ("password_hash", "TEXT NOT NULL DEFAULT ''"), ("created_at", "TEXT NOT NULL DEFAULT ''")],
        "subjects": [("name", "TEXT NOT NULL DEFAULT ''"), ("code", "TEXT")],
        "classes": [("name", "TEXT NOT NULL DEFAULT ''")],
        "attendance_sessions": [
            ("teacher_id", "INTEGER"), ("subject_id", "INTEGER"), ("class_id", "INTEGER"),
            ("started_at", "TEXT NOT NULL DEFAULT ''"), ("ended_at", "TEXT"),
            ("is_active", "INTEGER NOT NULL DEFAULT 1"),
        ],
        "college_settings": [("latitude", "REAL"), ("longitude", "REAL"), ("radius_m", "REAL NOT NULL DEFAULT 15"), ("updated_at", "TEXT NOT NULL DEFAULT ''")],
        "otp_verifications": [
            ("email", "TEXT NOT NULL DEFAULT ''"), ("purpose", "TEXT NOT NULL DEFAULT ''"),
            ("user_id", "INTEGER"), ("otp_hash", "TEXT NOT NULL DEFAULT ''"),
            ("expires_at", "TEXT NOT NULL DEFAULT ''"), ("attempts", "INTEGER NOT NULL DEFAULT 0"),
            ("verified", "INTEGER NOT NULL DEFAULT 0"), ("created_at", "TEXT NOT NULL DEFAULT ''"),
            ("last_sent_at", "TEXT NOT NULL DEFAULT ''"),
        ],
        "pending_registrations": [
            ("name", "TEXT NOT NULL DEFAULT ''"), ("course", "TEXT NOT NULL DEFAULT ''"),
            ("roll_number", "TEXT NOT NULL DEFAULT ''"), ("email", "TEXT NOT NULL DEFAULT ''"),
            ("password_hash", "TEXT NOT NULL DEFAULT ''"), ("expires_at", "TEXT NOT NULL DEFAULT ''"),
            ("created_at", "TEXT NOT NULL DEFAULT ''"),
        ],
        "rate_limits": [("attempts", "INTEGER NOT NULL DEFAULT 0"), ("window_started_at", "REAL NOT NULL DEFAULT 0")],
    }
    for table, columns in additive.items():
        for column, definition in columns:
            _ensure_column(db, table, column, definition)

    # Copy common legacy column names where present. These are additive mappings;
    # original columns and original rows remain untouched.
    for table, mapping in (("students", {"roll_no": "roll_number", "student_name": "name", "email_address": "email"}),
                           ("teachers", {"teacher_name": "name"})):
        current_columns = {row["name"] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}
        for old_name, new_name in mapping.items():
            if old_name in current_columns:
                db.execute(f"UPDATE {table} SET {new_name}={old_name} WHERE ({new_name} IS NULL OR {new_name}='') AND {old_name} IS NOT NULL")

    # Hash a legacy plaintext password column if a previous project version used it.
    for table in ("students", "teachers"):
        cols = {row["name"] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}
        if "password" in cols and "password_hash" in cols:
            rows = db.execute(f"SELECT id,password,password_hash FROM {table} WHERE password IS NOT NULL AND password<>''").fetchall()
            for row in rows:
                current_hash = str(row["password_hash"] or "")
                raw = str(row["password"])
                if current_hash:
                    hashed = current_hash
                elif raw.startswith(("scrypt:", "pbkdf2:")):
                    hashed = raw
                else:
                    hashed = generate_password_hash(raw)
                # Replace a legacy plaintext password column as well as populating the new hash field.
                db.execute(f"UPDATE {table} SET password_hash=?, password=? WHERE id=?", (hashed, hashed, row["id"]))
            if table == "students" and rows:
                # Existing accounts from a prior release were already enrolled; do not lock them out.
                db.execute("UPDATE students SET email_verified=1 WHERE email_verified=0 AND password_hash<>''")

    db.execute("INSERT OR IGNORE INTO college_settings (id, radius_m) VALUES (1, 15)")
    # Index creation is delayed until after compatibility columns have been added.
    for statement in (
        "CREATE INDEX IF NOT EXISTS idx_attendance_student ON attendance(student_id, marked_at)",
        "CREATE INDEX IF NOT EXISTS idx_attendance_teacher ON attendance(teacher_id, marked_at)",
        "CREATE INDEX IF NOT EXISTS idx_sessions_teacher ON attendance_sessions(teacher_id, started_at)",
        "CREATE INDEX IF NOT EXISTS idx_otp_email_purpose ON otp_verifications(email, purpose, created_at)",
    ):
        try:
            db.execute(statement)
        except sqlite3.OperationalError:
            # Some very old custom schemas may have a different key layout.
            pass
    # Preserve data even when a legacy attendance table contains old duplicate rows.
    try:
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_attendance_session_student ON attendance(session_id, student_id)")
    except sqlite3.IntegrityError:
        pass
    try:
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_students_roll_number ON students(roll_number)")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_students_email ON students(email)")
    except sqlite3.IntegrityError:
        # The older database may contain duplicates; new registrations are still validated.
        pass
    db.commit()
    db.close()


# -----------------------------------------------------------------------------
# General helpers, CSRF, sessions and rate limiting
# -----------------------------------------------------------------------------
def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso_now() -> str:
    return now_utc().isoformat()


def parse_dt(value: str | None):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def csrf_token() -> str:
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def protect_post_requests():
    csrf_token()
    if request.method == "POST":
        supplied = request.headers.get("X-CSRFToken") or request.form.get("csrf_token")
        if not supplied or not secrets.compare_digest(str(supplied), str(session.get("csrf_token", ""))):
            if request.is_json:
                return jsonify({"ok": False, "message": "Security token expired. Refresh the page and try again."}), 400
            abort(400, description="Security token expired. Refresh the page and try again.")


def role_required(role: str):
    """Require a valid login and re-check that the account is still active."""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            login_endpoints = {
                "student": "student_login",
                "teacher": "teacher_login",
                "admin": "admin_login",
            }
            if session.get("role") != role:
                if request.path.startswith("/api/") or request.is_json:
                    return jsonify({"ok": False, "message": "Please sign in to continue."}), 401
                return redirect(url_for(login_endpoints[role]))

            account_id = session.get(f"{role}_id")
            if role == "student":
                account = get_db().execute("SELECT is_active FROM students WHERE id=?", (account_id,)).fetchone()
                active = bool(account and account["is_active"])
            elif role == "teacher":
                account = get_db().execute("SELECT is_active FROM teachers WHERE id=?", (account_id,)).fetchone()
                active = bool(account and account["is_active"])
            else:
                account = get_db().execute("SELECT id FROM admins WHERE id=?", (account_id,)).fetchone()
                active = account is not None

            if not active:
                session.clear()
                if request.path.startswith("/api/") or request.is_json:
                    return jsonify({"ok": False, "message": "This account is inactive or no longer exists. Please sign in again."}), 403
                message = {
                    "student": "Your student account is inactive. Contact the administrator.",
                    "teacher": "Your teacher account is inactive. Contact the administrator.",
                    "admin": "This administrator account is no longer available. Please sign in again.",
                }[role]
                flash(message, "error")
                return redirect(url_for(login_endpoints[role]))
            return view(*args, **kwargs)
        return wrapped
    return decorator


def set_login(role: str, user_id: int):
    token = session.get("csrf_token")
    session.clear()
    session["csrf_token"] = token or secrets.token_urlsafe(32)
    session["role"] = role
    session[f"{role}_id"] = int(user_id)
    session.permanent = True


def clear_authenticated_identity():
    """End any previous login before starting a new OTP-gated account flow."""
    for key in ("role", "student_id", "teacher_id", "admin_id", "password_reset_student_id"):
        session.pop(key, None)


def rate_limit(key: str, limit: int = 10, seconds: int = 600) -> bool:
    """Small SQLite-backed limiter for credential/OTP endpoints."""
    db = get_db()
    current = time.time()
    row = db.execute("SELECT attempts, window_started_at FROM rate_limits WHERE rate_key=?", (key,)).fetchone()
    if not row or current - row["window_started_at"] >= seconds:
        db.execute("INSERT OR REPLACE INTO rate_limits(rate_key, attempts, window_started_at) VALUES(?,?,?)", (key, 1, current))
        db.commit()
        return True
    if row["attempts"] >= limit:
        return False
    db.execute("UPDATE rate_limits SET attempts=attempts+1 WHERE rate_key=?", (key,))
    db.commit()
    return True


def client_ip() -> str:
    # Do not trust X-Forwarded-For unless a trusted proxy is configured.
    return request.remote_addr or "unknown"


def password_is_valid(password: str) -> bool:
    return isinstance(password, str) and len(password) >= 8 and len(password) <= 128


def parse_finite_float(value: object) -> float | None:
    """Convert an external value to a finite float, rejecting missing/bool values."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def haversine_metres(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    a = min(1.0, max(0.0, a))
    return radius * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def insert_student_compat(name: str, course: str, roll: str, email: str, password_hash: str):
    """Insert into the current schema and populate common legacy NOT NULL columns."""
    db = get_db()
    known = {row["name"] for row in db.execute("PRAGMA table_info(students)").fetchall()}
    values = {
        "name": name, "course": course, "roll_number": roll, "email": email,
        "password_hash": password_hash, "is_active": 1, "email_verified": 1, "created_at": iso_now(),
        # Older releases occasionally used these alternative field names.
        "student_name": name, "roll_no": roll, "email_address": email, "password": password_hash,
    }
    fields = [field for field in values if field in known]
    sql = f"INSERT INTO students ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})"
    db.execute(sql, [values[field] for field in fields])


def insert_teacher_compat(name: str, email: str | None, password_hash: str):
    """Insert teacher data while supporting common legacy column names."""
    db = get_db()
    known = {row["name"] for row in db.execute("PRAGMA table_info(teachers)").fetchall()}
    values = {
        "name": name, "teacher_name": name, "email": email, "password_hash": password_hash,
        "password": password_hash, "is_active": 1, "created_at": iso_now(),
    }
    fields = [field for field in values if field in known]
    sql = f"INSERT INTO teachers ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})"
    db.execute(sql, [values[field] for field in fields])


def update_password_compat(table: str, user_id: int, password_hash: str):
    """Update the active hash and any legacy password column with the same hash."""
    if table not in {"students", "teachers"}:
        raise ValueError("Unsupported account table")
    db = get_db()
    known = {row["name"] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}
    assignments = ["password_hash=?"]
    values: list[object] = [password_hash]
    if "password" in known:
        assignments.append("password=?")
        values.append(password_hash)
    values.append(user_id)
    db.execute(f"UPDATE {table} SET {', '.join(assignments)} WHERE id=?", values)


def current_student():
    return get_db().execute("SELECT * FROM students WHERE id=?", (session.get("student_id"),)).fetchone()


def current_teacher():
    return get_db().execute("SELECT * FROM teachers WHERE id=?", (session.get("teacher_id"),)).fetchone()


def current_admin():
    return get_db().execute("SELECT * FROM admins WHERE id=?", (session.get("admin_id"),)).fetchone()


@app.context_processor
def inject_user_context():
    user = None
    role = session.get("role")
    if role == "student":
        user = get_db().execute("SELECT name FROM students WHERE id=?", (session.get("student_id"),)).fetchone()
    elif role == "teacher":
        user = get_db().execute("SELECT name FROM teachers WHERE id=?", (session.get("teacher_id"),)).fetchone()
    elif role == "admin":
        user = get_db().execute("SELECT admin_id AS name FROM admins WHERE id=?", (session.get("admin_id"),)).fetchone()
    return {"current_role": role, "current_user": user}


# -----------------------------------------------------------------------------
# Email OTP
# -----------------------------------------------------------------------------
def deliver_email_otp(email: str, otp: str, purpose: str) -> tuple[bool, str]:
    """Deliver an OTP through SMTP or a localhost-only development mailbox.

    In auto mode, SMTP is preferred when configured. If it is not configured,
    local development uses an in-memory mailbox so the application can be
    tested without making users create email-provider credentials. Production
    never falls back to this mailbox.
    """
    mode = app.config.get("OTP_DELIVERY_MODE", "auto")
    host = app.config.get("SMTP_HOST", "")
    smtp_email = app.config.get("SMTP_EMAIL", "")
    smtp_password = app.config.get("SMTP_PASSWORD", "")
    smtp_ready = all((host, smtp_email, smtp_password))
    is_development = app.config.get("APP_ENV", "development") not in {"production", "prod"}

    if mode not in {"auto", "local", "smtp"}:
        return False, "OTP delivery mode is invalid. Use auto, local, or smtp."

    if mode == "smtp" and not smtp_ready:
        return False, "SMTP delivery is selected but SMTP settings are incomplete."

    if mode != "local" and smtp_ready:
        labels = {
            "register": "complete your student registration",
            "login": "sign in to your student account",
            "reset": "reset your student password",
        }
        msg = EmailMessage()
        msg["Subject"] = "Smart QR Attendance - Email Verification Code"
        msg["From"] = smtp_email
        msg["To"] = email
        msg.set_content(
            f"Your verification code to {labels.get(purpose, 'verify your account')} is: {otp}\n\n"
            f"This code expires in {app.config['OTP_MINUTES']} minutes. Do not share it with anyone.\n\n"
            "If you did not request this code, you can ignore this email."
        )
        try:
            with smtplib.SMTP(host, app.config["SMTP_PORT"], timeout=20) as server:
                server.ehlo()
                if app.config["SMTP_USE_TLS"]:
                    server.starttls()
                    server.ehlo()
                server.login(smtp_email, smtp_password)
                server.send_message(msg)
            return True, "OTP sent successfully. Check your email inbox."
        except (smtplib.SMTPException, OSError) as exc:
            app.logger.error("OTP email delivery failed: %s", type(exc).__name__)
            if mode == "smtp" or not is_development:
                return False, "Email delivery failed. Check the SMTP settings and try again."
            # In auto mode, SMTP connection failures are not silently converted
            # into local delivery; that would make a real-email test misleading.
            return False, "Email delivery failed. Check the SMTP settings and try again."

    if is_development and mode in {"auto", "local"}:
        # Keep only the newest message for this recipient and OTP purpose so
        # the local mailbox cannot present a superseded code as current.
        DEV_EMAIL_OUTBOX[:] = [
            item for item in DEV_EMAIL_OUTBOX
            if not (item.get("email") == email and item.get("purpose_code") == purpose)
        ]
        labels = {
            "register": "Student registration",
            "login": "Student login",
            "reset": "Student password recovery",
        }
        DEV_EMAIL_OUTBOX.insert(0, {
            "email": email,
            "purpose": labels.get(purpose, "Email verification"),
            "purpose_code": purpose,
            "otp": otp,
            "sent_at": iso_now(),
            "expires_at": (now_utc() + timedelta(minutes=app.config["OTP_MINUTES"])).isoformat(),
        })
        del DEV_EMAIL_OUTBOX[25:]
        return True, "Verification code generated. Open the local development mailbox to view it."

    return False, "Email service is not configured. Configure SMTP to deliver OTPs to real email inboxes."

def send_otp(email: str, purpose: str, user_id: int | None = None, enforce_cooldown: bool = False) -> tuple[bool, str]:
    db = get_db()
    db.execute("DELETE FROM otp_verifications WHERE expires_at < ?", (iso_now(),))
    db.execute("DELETE FROM pending_registrations WHERE expires_at < ?", (iso_now(),))
    latest = db.execute(
        "SELECT last_sent_at FROM otp_verifications WHERE email=? AND purpose=? ORDER BY id DESC LIMIT 1",
        (email.lower(), purpose),
    ).fetchone()
    if latest and enforce_cooldown:
        sent_at = parse_dt(latest["last_sent_at"])
        if sent_at:
            remaining = app.config["OTP_RESEND_SECONDS"] - (now_utc() - sent_at).total_seconds()
            if remaining > 0:
                return False, f"Please wait {int(remaining) + 1} seconds before requesting another OTP."
    otp = f"{secrets.randbelow(1_000_000):06d}"
    ok, message = deliver_email_otp(email, otp, purpose)
    if not ok:
        return False, message
    db.execute("DELETE FROM otp_verifications WHERE email=? AND purpose=?", (email.lower(), purpose))
    created = now_utc()
    db.execute(
        """INSERT INTO otp_verifications(email,purpose,user_id,otp_hash,expires_at,attempts,verified,created_at,last_sent_at)
           VALUES(?,?,?,?,?,0,0,?,?)""",
        (email.lower(), purpose, user_id, generate_password_hash(otp),
         (created + timedelta(minutes=app.config["OTP_MINUTES"])).isoformat(), created.isoformat(), created.isoformat()),
    )
    db.commit()
    return True, message


def verify_otp(email: str, purpose: str, entered: str) -> tuple[bool, str, int | None]:
    db = get_db()
    row = db.execute(
        "SELECT * FROM otp_verifications WHERE email=? AND purpose=? ORDER BY id DESC LIMIT 1",
        (email.lower(), purpose),
    ).fetchone()
    if not row:
        return False, "No active verification code was found. Request a new OTP.", None
    if row["verified"]:
        return False, "This OTP has already been used. Request a new one.", row["user_id"]
    expiry = parse_dt(row["expires_at"])
    if not expiry or now_utc() > expiry:
        db.execute("DELETE FROM otp_verifications WHERE id=?", (row["id"],))
        db.commit()
        return False, "OTP expired. Request a new verification code.", row["user_id"]
    if row["attempts"] >= app.config["OTP_MAX_ATTEMPTS"]:
        return False, "Maximum attempts reached. Request a new OTP after the resend cooldown.", row["user_id"]
    db.execute("UPDATE otp_verifications SET attempts=attempts+1 WHERE id=?", (row["id"],))
    db.commit()
    if not check_password_hash(row["otp_hash"], entered):
        remaining = app.config["OTP_MAX_ATTEMPTS"] - row["attempts"] - 1
        return False, f"Incorrect OTP. {remaining} attempt(s) remaining.", row["user_id"]
    db.execute("UPDATE otp_verifications SET verified=1 WHERE id=?", (row["id"],))
    db.commit()
    return True, "Email verification successful.", row["user_id"]


# -----------------------------------------------------------------------------
# Public homepage and student account flows
# -----------------------------------------------------------------------------
@app.get("/__dev/mailbox")
def dev_otp_mailbox():
    # This endpoint is intentionally available only on the same computer.
    if not local_otp_mailbox_enabled() or request.remote_addr not in {"127.0.0.1", "::1", "localhost"}:
        abort(404)
    response = make_response(render_template("dev_mailbox.html", messages=DEV_EMAIL_OUTBOX))
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@app.get("/")
def index():
    return render_template("index.html")


@app.route("/student/register", methods=["GET", "POST"])
def student_register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        course = request.form.get("course", "").strip()
        roll = request.form.get("roll_number", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        if not all([name, course, roll, email, password, confirm]):
            flash("Complete all fields before continuing.", "error")
        elif not EMAIL_RE.match(email):
            flash("Enter a valid email address.", "error")
        elif not password_is_valid(password):
            flash("Password must contain at least 8 characters.", "error")
        elif password != confirm:
            flash("Password and confirmation do not match.", "error")
        elif not rate_limit(f"register:{client_ip()}", 8, 600):
            flash("Too many registration requests. Please try again later.", "error")
        else:
            db = get_db()
            duplicate = db.execute("SELECT 1 FROM students WHERE lower(roll_number)=lower(?) OR lower(email)=lower(?)", (roll, email)).fetchone()
            pending_duplicate = db.execute("SELECT 1 FROM pending_registrations WHERE (lower(roll_number)=lower(?) OR lower(email)=lower(?)) AND email<>?", (roll, email, email)).fetchone()
            if duplicate or pending_duplicate:
                flash("That roll number or email address is already registered.", "error")
            else:
                db.execute("DELETE FROM pending_registrations WHERE lower(email)=lower(?)", (email,))
                db.execute(
                    "INSERT INTO pending_registrations(name,course,roll_number,email,password_hash,expires_at,created_at) VALUES(?,?,?,?,?,?,?)",
                    (name, course, roll, email, generate_password_hash(password), (now_utc()+timedelta(minutes=15)).isoformat(), iso_now()),
                )
                db.commit()
                ok, message = send_otp(email, "register")
                if ok:
                    clear_authenticated_identity()
                    session.pop("pending_student_id", None)
                    session["pending_otp_email"] = email
                    session["pending_otp_purpose"] = "register"
                    flash(message, "success")
                    return redirect(url_for("student_verify_otp"))
                flash(message, "error")
    return render_template("student_register.html")


@app.route("/student/login", methods=["GET", "POST"])
def student_login():
    if request.method == "POST":
        roll = request.form.get("roll_number", "").strip()
        password = request.form.get("password", "")
        key = f"student-login:{client_ip()}:{roll.lower()}"
        if not rate_limit(key, 8, 600):
            flash("Too many login attempts. Please try again later.", "error")
        else:
            student = get_db().execute("SELECT * FROM students WHERE lower(roll_number)=lower(?)", (roll,)).fetchone()
            if not student or not student["is_active"] or not student["password_hash"] or not check_password_hash(student["password_hash"], password):
                flash("Invalid roll number or password, or the account is inactive.", "error")
            elif not student["email_verified"]:
                flash("This account has not completed email verification. Contact the administrator.", "error")
            else:
                ok, message = send_otp(student["email"], "login", student["id"])
                if ok:
                    clear_authenticated_identity()
                    session["pending_otp_email"] = student["email"]
                    session["pending_otp_purpose"] = "login"
                    session["pending_student_id"] = student["id"]
                    flash(message, "success")
                    return redirect(url_for("student_verify_otp"))
                flash(message, "error")
    return render_template("student_login.html")


@app.route("/student/forgot-password", methods=["GET", "POST"])
def student_forgot_password():
    if request.method == "POST":
        roll = request.form.get("roll_number", "").strip()
        email = request.form.get("email", "").strip().lower()
        if not rate_limit(f"student-forgot:{client_ip()}", 5, 600):
            flash("Too many requests. Please try again later.", "error")
        else:
            student = get_db().execute("SELECT * FROM students WHERE lower(roll_number)=lower(?) AND lower(email)=lower(?) AND is_active=1 AND email_verified=1", (roll, email)).fetchone()
            if not student:
                flash("No active verified account matches those details.", "error")
            else:
                ok, message = send_otp(student["email"], "reset", student["id"])
                if ok:
                    clear_authenticated_identity()
                    session["pending_otp_email"] = student["email"]
                    session["pending_otp_purpose"] = "reset"
                    session["pending_student_id"] = student["id"]
                    flash(message, "success")
                    return redirect(url_for("student_verify_otp"))
                flash(message, "error")
    return render_template("student_forgot_password.html")


@app.route("/student/verify-otp", methods=["GET", "POST"])
def student_verify_otp():
    email = session.get("pending_otp_email")
    purpose = session.get("pending_otp_purpose")
    if not email or purpose not in {"register", "login", "reset"}:
        flash("Start the registration, login, or password recovery process first.", "error")
        return redirect(url_for("student_login"))
    if request.method == "POST":
        entered = request.form.get("otp", "").strip()
        if not re.fullmatch(r"\d{6}", entered):
            flash("Enter the six-digit verification code.", "error")
        else:
            ok, message, user_id = verify_otp(email, purpose, entered)
            if not ok:
                flash(message, "error")
            elif purpose == "register":
                db = get_db()
                pending = db.execute("SELECT * FROM pending_registrations WHERE lower(email)=lower(?)", (email,)).fetchone()
                if not pending or (parse_dt(pending["expires_at"]) or now_utc()) < now_utc():
                    flash("Registration request expired. Please register again.", "error")
                else:
                    try:
                        insert_student_compat(pending["name"], pending["course"], pending["roll_number"], pending["email"], pending["password_hash"])
                        db.execute("DELETE FROM pending_registrations WHERE id=?", (pending["id"],))
                        db.commit()
                        session.pop("pending_otp_email", None)
                        session.pop("pending_otp_purpose", None)
                        session.pop("pending_student_id", None)
                        flash("Registration completed. You can now sign in.", "success")
                        return redirect(url_for("student_login"))
                    except sqlite3.IntegrityError:
                        db.rollback()
                        flash("The roll number or email address has already been registered.", "error")
            elif purpose == "login":
                raw_sid = session.get("pending_student_id") or user_id
                if raw_sid is None:
                    session.pop("pending_student_id", None)
                    flash("Your login verification has expired. Please sign in again.", "error")
                    return redirect(url_for("student_login"))
                try:
                    sid = int(raw_sid)
                except (TypeError, ValueError):
                    session.pop("pending_student_id", None)
                    flash("Your login verification is invalid. Please sign in again.", "error")
                    return redirect(url_for("student_login"))
                student = get_db().execute(
                    "SELECT id,is_active FROM students WHERE id=?", (sid,)
                ).fetchone()
                if not student or not student["is_active"]:
                    flash("This student account is inactive or no longer exists.", "error")
                else:
                    set_login("student", int(student["id"]))
                    return redirect(url_for("student_dashboard"))
            elif purpose == "reset":
                session["password_reset_student_id"] = session.get("pending_student_id") or user_id
                session.pop("pending_otp_email", None)
                session.pop("pending_otp_purpose", None)
                session.pop("pending_student_id", None)
                return redirect(url_for("student_reset_password"))
    return render_template(
        "student_otp.html", email=email, purpose=purpose,
        local_otp_mailbox=local_otp_mailbox_enabled(),
    )


@app.route("/student/reset-password", methods=["GET", "POST"])
def student_reset_password():
    student_id = session.get("password_reset_student_id")
    if not student_id:
        return redirect(url_for("student_forgot_password"))
    if request.method == "POST":
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        if not password_is_valid(password):
            flash("Password must contain at least 8 characters.", "error")
        elif password != confirm:
            flash("Password and confirmation do not match.", "error")
        else:
            db = get_db()
            update_password_compat("students", student_id, generate_password_hash(password))
            db.commit()
            session.pop("password_reset_student_id", None)
            flash("Password updated successfully. Sign in with your new password.", "success")
            return redirect(url_for("student_login"))
    return render_template("student_reset_password.html")


@app.post("/student/resend-otp")
def student_resend_otp():
    email = session.get("pending_otp_email")
    purpose = session.get("pending_otp_purpose")
    if not email or purpose not in {"register", "login", "reset"}:
        flash("There is no pending verification request.", "error")
        return redirect(url_for("student_login"))
    ok, message = send_otp(email, purpose, session.get("pending_student_id"), enforce_cooldown=True)
    flash(message, "success" if ok else "error")
    return redirect(url_for("student_verify_otp"))


@app.get("/student/dashboard")
@role_required("student")
def student_dashboard():
    student = current_student()
    if not student or not student["is_active"]:
        session.clear()
        return redirect(url_for("student_login"))
    db = get_db()
    total = db.execute(
        "SELECT COUNT(*) AS n FROM attendance_sessions s JOIN classes c ON c.id=s.class_id WHERE c.id IN (SELECT class_id FROM attendance WHERE student_id=?)",
        (student["id"],),
    ).fetchone()["n"]
    present = db.execute("SELECT COUNT(*) AS n FROM attendance WHERE student_id=?", (student["id"],)).fetchone()["n"]
    # Count sessions matching the student's course/class labels where configured; otherwise show marked total.
    total = max(total, present)
    percentage = round((present / total) * 100, 1) if total else 0.0
    subject_stats = db.execute(
        """SELECT sub.name AS subject_name, COUNT(DISTINCT s.id) AS total_classes,
                  COUNT(DISTINCT a.id) AS present_classes
           FROM attendance_sessions s JOIN subjects sub ON sub.id=s.subject_id
           LEFT JOIN attendance a ON a.session_id=s.id AND a.student_id=?
           WHERE s.class_id IN (SELECT DISTINCT class_id FROM attendance WHERE student_id=?)
           GROUP BY sub.id, sub.name ORDER BY sub.name""",
        (student["id"], student["id"]),
    ).fetchall()
    recent = db.execute(
        """SELECT a.*, sub.name AS subject_name, t.name AS teacher_name, cl.name AS class_name
           FROM attendance a JOIN subjects sub ON sub.id=a.subject_id JOIN teachers t ON t.id=a.teacher_id
           JOIN classes cl ON cl.id=a.class_id WHERE a.student_id=? ORDER BY a.marked_at DESC LIMIT 8""",
        (student["id"],),
    ).fetchall()
    return render_template("student_dashboard.html", student=student, total=total, present=present,
                           percentage=percentage, recent=recent, subject_stats=subject_stats)


@app.get("/student/history")
@role_required("student")
def student_history():
    student = current_student()
    rows = get_db().execute(
        """SELECT a.*, sub.name AS subject_name, t.name AS teacher_name, cl.name AS class_name
           FROM attendance a JOIN subjects sub ON sub.id=a.subject_id JOIN teachers t ON t.id=a.teacher_id
           JOIN classes cl ON cl.id=a.class_id WHERE a.student_id=? ORDER BY a.marked_at DESC""",
        (student["id"],),
    ).fetchall()
    return render_template("student_history.html", rows=rows)


@app.get("/student/scanner")
@role_required("student")
def student_scanner():
    return render_template("student_scanner.html")


@app.post("/student/change-password")
@role_required("student")
def student_change_password():
    old = request.form.get("old_password", "")
    new = request.form.get("new_password", "")
    confirm = request.form.get("confirm_password", "")
    student = current_student()
    if not student or not check_password_hash(student["password_hash"], old):
        flash("Current password is incorrect.", "error")
    elif not password_is_valid(new):
        flash("New password must contain at least 8 characters.", "error")
    elif new != confirm:
        flash("New password and confirmation do not match.", "error")
    else:
        db = get_db()
        update_password_compat("students", student["id"], generate_password_hash(new))
        db.commit()
        flash("Password changed successfully.", "success")
    return redirect(url_for("student_dashboard"))


@app.post("/student/logout")
@role_required("student")
def student_logout():
    session.clear()
    flash("You have been signed out.", "success")
    return redirect(url_for("index"))


# -----------------------------------------------------------------------------
# Teacher portal and independent attendance sessions
# -----------------------------------------------------------------------------
@app.route("/teacher/login", methods=["GET", "POST"])
def teacher_login():
    db = get_db()
    teachers = db.execute("SELECT id,name FROM teachers WHERE is_active=1 ORDER BY name COLLATE NOCASE").fetchall()
    if request.method == "POST":
        teacher_id = request.form.get("teacher_id", type=int)
        password = request.form.get("password", "")
        if not rate_limit(f"teacher-login:{client_ip()}", 10, 600):
            flash("Too many login attempts. Please try again later.", "error")
        else:
            teacher = db.execute("SELECT * FROM teachers WHERE id=? AND is_active=1", (teacher_id,)).fetchone()
            if not teacher or not check_password_hash(teacher["password_hash"], password):
                flash("Invalid teacher selection or password.", "error")
            else:
                set_login("teacher", teacher["id"])
                return redirect(url_for("teacher_dashboard"))
    return render_template("teacher_login.html", teachers=teachers)


@app.get("/teacher/dashboard")
@role_required("teacher")
def teacher_dashboard():
    teacher = current_teacher()
    if not teacher or not teacher["is_active"]:
        session.clear()
        flash("Your teacher account is inactive. Contact the administrator.", "error")
        return redirect(url_for("teacher_login"))
    db = get_db()
    subjects = db.execute("SELECT * FROM subjects ORDER BY name").fetchall()
    classes = db.execute("SELECT * FROM classes ORDER BY name").fetchall()
    active = db.execute(
        """SELECT s.*, sub.name AS subject_name, c.name AS class_name,
           (SELECT COUNT(*) FROM attendance a WHERE a.session_id=s.id) AS attendance_count
           FROM attendance_sessions s JOIN subjects sub ON sub.id=s.subject_id JOIN classes c ON c.id=s.class_id
           WHERE s.teacher_id=? AND s.is_active=1 ORDER BY s.started_at DESC""", (teacher["id"],)
    ).fetchall()
    recent = db.execute(
        """SELECT s.*, sub.name AS subject_name, c.name AS class_name,
           (SELECT COUNT(*) FROM attendance a WHERE a.session_id=s.id) AS attendance_count
           FROM attendance_sessions s JOIN subjects sub ON sub.id=s.subject_id JOIN classes c ON c.id=s.class_id
           WHERE s.teacher_id=? ORDER BY s.started_at DESC LIMIT 8""", (teacher["id"],)
    ).fetchall()
    total_sessions = db.execute("SELECT COUNT(*) AS n FROM attendance_sessions WHERE teacher_id=?", (teacher["id"],)).fetchone()["n"]
    return render_template("teacher_dashboard.html", teacher=teacher, subjects=subjects, classes=classes,
                           active=active, recent=recent, total_sessions=total_sessions)


@app.post("/teacher/sessions/start")
@role_required("teacher")
def teacher_start_session():
    subject_id = request.form.get("subject_id", type=int)
    class_id = request.form.get("class_id", type=int)
    db = get_db()
    subject = db.execute("SELECT id FROM subjects WHERE id=?", (subject_id,)).fetchone()
    class_row = db.execute("SELECT id FROM classes WHERE id=?", (class_id,)).fetchone()
    if not subject or not class_row:
        flash("Select a valid subject and class/section. Ask the administrator to configure them if the list is empty.", "error")
    else:
        sid = str(uuid.uuid4())
        db.execute(
            "INSERT INTO attendance_sessions(id,teacher_id,subject_id,class_id,started_at,is_active) VALUES(?,?,?,?,?,1)",
            (sid, session["teacher_id"], subject_id, class_id, iso_now()),
        )
        db.commit()
        flash("Attendance session started. The QR code will refresh every 15 seconds.", "success")
        return redirect(url_for("teacher_session_detail", session_id=sid))
    return redirect(url_for("teacher_dashboard"))


@app.post("/teacher/sessions/<session_id>/stop")
@role_required("teacher")
def teacher_stop_session(session_id):
    db = get_db()
    result = db.execute("UPDATE attendance_sessions SET is_active=0, ended_at=? WHERE id=? AND teacher_id=? AND is_active=1",
                        (iso_now(), session_id, session["teacher_id"]))
    db.commit()
    flash("Attendance session stopped." if result.rowcount else "That active session could not be found.", "success" if result.rowcount else "error")
    return redirect(url_for("teacher_dashboard"))


@app.get("/teacher/sessions/<session_id>")
@role_required("teacher")
def teacher_session_detail(session_id):
    s = get_db().execute(
        """SELECT s.*, sub.name AS subject_name, c.name AS class_name, t.name AS teacher_name
           FROM attendance_sessions s JOIN subjects sub ON sub.id=s.subject_id JOIN classes c ON c.id=s.class_id
           JOIN teachers t ON t.id=s.teacher_id WHERE s.id=? AND s.teacher_id=?""",
        (session_id, session["teacher_id"]),
    ).fetchone()
    if not s:
        abort(404)
    rows = attendance_rows_for_session(session_id)
    return render_template("teacher_session.html", attendance_session=s, rows=rows)


def attendance_rows_for_session(session_id):
    return get_db().execute(
        """SELECT a.*, st.name AS student_name, st.roll_number, st.course
           FROM attendance a JOIN students st ON st.id=a.student_id
           WHERE a.session_id=? ORDER BY a.marked_at DESC""", (session_id,)
    ).fetchall()


@app.get("/teacher/sessions/<session_id>/qr")
@role_required("teacher")
def teacher_session_qr(session_id):
    s = get_db().execute("SELECT id,is_active FROM attendance_sessions WHERE id=? AND teacher_id=?", (session_id, session["teacher_id"])).fetchone()
    if not s or not s["is_active"]:
        return jsonify({"ok": False, "message": "This attendance session is no longer active."}), 404
    serializer = get_qr_serializer()
    token = serializer.dumps({"session_id": session_id, "nonce": secrets.token_urlsafe(12)})
    image = qrcode.make(token)
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    response = jsonify({"ok": True, "image": f"data:image/png;base64,{encoded}", "expires_in": app.config["QR_TOKEN_SECONDS"], "refreshed_at": iso_now()})
    response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


@app.get("/teacher/sessions/<session_id>/attendance")
@role_required("teacher")
def teacher_session_attendance_api(session_id):
    s = get_db().execute("SELECT id FROM attendance_sessions WHERE id=? AND teacher_id=?", (session_id, session["teacher_id"])).fetchone()
    if not s:
        return jsonify({"ok": False, "message": "Session not found."}), 404
    rows = attendance_rows_for_session(session_id)
    return jsonify({"ok": True, "records": [dict(student=r["student_name"], roll=r["roll_number"], course=r["course"], time=r["marked_at"], status=r["status"]) for r in rows]})


@app.get("/teacher/reports")
@role_required("teacher")
def teacher_reports():
    rows = get_report_rows(role="teacher", user_id=session["teacher_id"], filters=request.args)
    return render_template("reports.html", rows=rows, title="Teacher Attendance Reports", export_endpoint="teacher_report_export")


@app.get("/teacher/reports/export/<fmt>")
@role_required("teacher")
def teacher_report_export(fmt):
    rows = get_report_rows(role="teacher", user_id=session["teacher_id"], filters=request.args)
    return export_report(rows, fmt, "teacher_attendance_report")


@app.post("/teacher/logout")
@role_required("teacher")
def teacher_logout():
    session.clear()
    flash("You have been signed out.", "success")
    return redirect(url_for("index"))


# -----------------------------------------------------------------------------
# QR attendance API with server-side signature and geofence validation
# -----------------------------------------------------------------------------
@app.post("/student/attendance/mark")
@role_required("student")
def mark_attendance():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "message": "Invalid attendance request. Scan the teacher's active QR code again."}), 400
    token_value = payload.get("token")
    token = token_value if isinstance(token_value, str) else ""
    try:
        serializer = get_qr_serializer()
        data = serializer.loads(token, max_age=app.config["QR_TOKEN_SECONDS"])
    except SignatureExpired:
        return jsonify({"ok": False, "message": "This QR code has expired. Scan the latest code shown by your teacher."}), 400
    except (BadSignature, ValueError, TypeError):
        return jsonify({"ok": False, "message": "Invalid QR code. Scan the active code displayed by your teacher."}), 400

    sid = data.get("session_id") if isinstance(data, dict) else None
    db = get_db()
    attendance_session = db.execute("SELECT * FROM attendance_sessions WHERE id=? AND is_active=1", (sid,)).fetchone()
    if not attendance_session:
        return jsonify({"ok": False, "message": "The attendance session has ended or is unavailable."}), 400
    student = db.execute("SELECT * FROM students WHERE id=? AND is_active=1 AND email_verified=1", (session["student_id"],)).fetchone()
    if not student:
        return jsonify({"ok": False, "message": "Your student account is inactive."}), 403

    lat = parse_finite_float(payload.get("latitude"))
    lon = parse_finite_float(payload.get("longitude"))
    accuracy = parse_finite_float(payload.get("accuracy"))
    if lat is None or lon is None or accuracy is None:
        return jsonify({"ok": False, "message": "Location verification is required. Allow location access and try again."}), 400
    if not (-90 <= lat <= 90) or not (-180 <= lon <= 180) or accuracy < 0:
        return jsonify({"ok": False, "message": "The location reading is invalid. Try again with location services enabled."}), 400

    settings = db.execute("SELECT * FROM college_settings WHERE id=1").fetchone()
    if settings is None:
        return jsonify({"ok": False, "message": "College location has not been configured by the administrator."}), 400
    college_lat = parse_finite_float(settings["latitude"])
    college_lon = parse_finite_float(settings["longitude"])
    radius = parse_finite_float(settings["radius_m"])
    if college_lat is None or college_lon is None or radius is None or radius <= 0:
        return jsonify({"ok": False, "message": "College location has not been configured correctly by the administrator."}), 400
    if accuracy > min(radius, float(app.config["MAX_GPS_ACCURACY_METRES"])):
        return jsonify({"ok": False, "message": f"Location accuracy is too low ({accuracy:.1f} m). Move to an open area and try again."}), 400
    distance = haversine_metres(lat, lon, college_lat, college_lon)
    if distance > radius:
        return jsonify({"ok": False, "message": f"Location verification failed. You are approximately {distance:.1f} m from the authorized college location; the allowed radius is {radius:.0f} m."}), 403

    duplicate = db.execute("SELECT 1 FROM attendance WHERE session_id=? AND student_id=? LIMIT 1", (sid, student["id"])).fetchone()
    if duplicate:
        return jsonify({"ok": False, "message": "Attendance has already been marked for this session."}), 409
    try:
        db.execute(
            """INSERT INTO attendance(session_id,student_id,teacher_id,subject_id,class_id,marked_at,status,
               latitude,longitude,accuracy_m,distance_m,location_verified)
               VALUES(?,?,?,?,?,?, 'Present',?,?,?,?,1)""",
            (sid, student["id"], attendance_session["teacher_id"], attendance_session["subject_id"],
             attendance_session["class_id"], iso_now(), lat, lon, accuracy, distance),
        )
        db.commit()
    except sqlite3.IntegrityError:
        return jsonify({"ok": False, "message": "Attendance has already been marked for this session."}), 409
    return jsonify({"ok": True, "message": "Attendance successfully marked.", "distance_m": round(distance, 1), "accuracy_m": round(accuracy, 1)})


# -----------------------------------------------------------------------------
# Admin setup, login, dashboard and management
# -----------------------------------------------------------------------------
@app.route("/admin/setup", methods=["GET", "POST"])
def admin_setup():
    # Bootstrap page is deliberately limited to local access before the first admin exists.
    if request.remote_addr not in {"127.0.0.1", "::1", "localhost"}:
        abort(404)
    db = get_db()
    if db.execute("SELECT COUNT(*) AS n FROM admins").fetchone()["n"]:
        abort(404)
    if request.method == "POST":
        admin_id = request.form.get("admin_id", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        if not admin_id or len(admin_id) < 4:
            flash("Admin ID must contain at least 4 characters.", "error")
        elif not password_is_valid(password):
            flash("Password must contain at least 8 characters.", "error")
        elif password != confirm:
            flash("Password and confirmation do not match.", "error")
        else:
            db.execute("INSERT INTO admins(admin_id,password_hash,created_at) VALUES(?,?,?)", (admin_id, generate_password_hash(password), iso_now()))
            db.commit()
            flash("Initial administrator account created. Sign in to the separate Admin Portal.", "success")
            return redirect(url_for("admin_login"))
    return render_template("admin_setup.html")


@app.route("/login/admin", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        admin_id = request.form.get("admin_id", "").strip()
        password = request.form.get("password", "")
        if not rate_limit(f"admin-login:{client_ip()}", 8, 600):
            flash("Too many login attempts. Please try again later.", "error")
        else:
            admin = get_db().execute("SELECT * FROM admins WHERE lower(admin_id)=lower(?)", (admin_id,)).fetchone()
            if not admin or not check_password_hash(admin["password_hash"], password):
                flash("Invalid Admin ID or password.", "error")
            else:
                set_login("admin", admin["id"])
                return redirect(url_for("admin_dashboard"))
    return render_template("admin_login.html")


@app.get("/admin/dashboard")
@role_required("admin")
def admin_dashboard():
    db = get_db()
    counts = {
        "students": db.execute("SELECT COUNT(*) n FROM students").fetchone()["n"],
        "teachers": db.execute("SELECT COUNT(*) n FROM teachers").fetchone()["n"],
        "active_teachers": db.execute("SELECT COUNT(*) n FROM teachers WHERE is_active=1").fetchone()["n"],
        "inactive_teachers": db.execute("SELECT COUNT(*) n FROM teachers WHERE is_active=0").fetchone()["n"],
        "sessions": db.execute("SELECT COUNT(*) n FROM attendance_sessions").fetchone()["n"],
        "records": db.execute("SELECT COUNT(*) n FROM attendance").fetchone()["n"],
    }
    recent = db.execute(
        """SELECT s.*,t.name teacher_name,sub.name subject_name,c.name class_name
           FROM attendance_sessions s JOIN teachers t ON t.id=s.teacher_id JOIN subjects sub ON sub.id=s.subject_id
           JOIN classes c ON c.id=s.class_id ORDER BY s.started_at DESC LIMIT 8"""
    ).fetchall()
    return render_template("admin_dashboard.html", counts=counts, recent=recent)


@app.route("/admin/teachers", methods=["GET", "POST"])
@role_required("admin")
def admin_teachers():
    db = get_db()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower() or None
        password = request.form.get("password", "")
        if not name:
            flash("Teacher name is required.", "error")
        elif email and not EMAIL_RE.match(email):
            flash("Enter a valid teacher email address.", "error")
        elif not password_is_valid(password):
            flash("Teacher password must contain at least 8 characters.", "error")
        else:
            try:
                insert_teacher_compat(name, email, generate_password_hash(password))
                db.commit()
                flash("Teacher account created and activated.", "success")
            except sqlite3.IntegrityError:
                flash("That teacher email address is already in use.", "error")
    teachers = db.execute("SELECT id,name,email,is_active,created_at FROM teachers ORDER BY name COLLATE NOCASE").fetchall()
    return render_template("admin_teachers.html", teachers=teachers)


@app.route("/admin/teachers/<int:teacher_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def admin_edit_teacher(teacher_id):
    db = get_db()
    teacher = db.execute("SELECT * FROM teachers WHERE id=?", (teacher_id,)).fetchone()
    if not teacher:
        abort(404)
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower() or None
        if not name or (email and not EMAIL_RE.match(email)):
            flash("Enter a teacher name and a valid email address.", "error")
        else:
            try:
                db.execute("UPDATE teachers SET name=?,email=? WHERE id=?", (name, email, teacher_id))
                teacher_columns = {r["name"] for r in db.execute("PRAGMA table_info(teachers)").fetchall()}
                if "teacher_name" in teacher_columns:
                    db.execute("UPDATE teachers SET teacher_name=? WHERE id=?", (name, teacher_id))
                db.commit()
                flash("Teacher information updated.", "success")
                return redirect(url_for("admin_teachers"))
            except sqlite3.IntegrityError:
                flash("That email address is already assigned to another teacher.", "error")
    return render_template("admin_edit_teacher.html", teacher=teacher)


@app.post("/admin/teachers/<int:teacher_id>/toggle")
@role_required("admin")
def admin_toggle_teacher(teacher_id):
    db = get_db()
    teacher = db.execute("SELECT is_active FROM teachers WHERE id=?", (teacher_id,)).fetchone()
    if not teacher:
        abort(404)
    new_status = 0 if teacher["is_active"] else 1
    db.execute("UPDATE teachers SET is_active=? WHERE id=?", (new_status, teacher_id))
    if not new_status:
        db.execute("UPDATE attendance_sessions SET is_active=0,ended_at=? WHERE teacher_id=? AND is_active=1", (iso_now(), teacher_id))
    db.commit()
    flash("Teacher activated." if new_status else "Teacher deactivated. Active sessions were stopped.", "success")
    return redirect(url_for("admin_teachers"))


@app.post("/admin/teachers/<int:teacher_id>/reset-password")
@role_required("admin")
def admin_reset_teacher_password(teacher_id):
    password = request.form.get("new_password", "")
    confirm = request.form.get("confirm_password", "")
    if not password_is_valid(password) or password != confirm:
        flash("Enter matching passwords with at least 8 characters.", "error")
    else:
        db = get_db()
        exists = db.execute("SELECT 1 FROM teachers WHERE id=?", (teacher_id,)).fetchone()
        if exists:
            update_password_compat("teachers", teacher_id, generate_password_hash(password))
        db.commit()
        flash("Teacher password reset successfully." if exists else "Teacher not found.", "success" if exists else "error")
    return redirect(url_for("admin_teachers"))


@app.post("/admin/teachers/<int:teacher_id>/delete")
@role_required("admin")
def admin_delete_teacher(teacher_id):
    db = get_db()
    used = db.execute("SELECT 1 FROM attendance_sessions WHERE teacher_id=? LIMIT 1", (teacher_id,)).fetchone()
    if used:
        flash("This teacher has attendance history. Deactivate the account instead of deleting it.", "error")
    else:
        result = db.execute("DELETE FROM teachers WHERE id=?", (teacher_id,))
        db.commit()
        flash("Teacher account deleted." if result.rowcount else "Teacher not found.", "success" if result.rowcount else "error")
    return redirect(url_for("admin_teachers"))


@app.get("/admin/students")
@role_required("admin")
def admin_students():
    q = request.args.get("q", "").strip()
    db = get_db()
    if q:
        students = db.execute("SELECT * FROM students WHERE name LIKE ? OR roll_number LIKE ? ORDER BY name", (f"%{q}%", f"%{q}%")).fetchall()
    else:
        students = db.execute("SELECT * FROM students ORDER BY created_at DESC").fetchall()
    return render_template("admin_students.html", students=students, q=q)


@app.get("/admin/students/<int:student_id>")
@role_required("admin")
def admin_student_detail(student_id):
    db = get_db()
    student = db.execute("SELECT * FROM students WHERE id=?", (student_id,)).fetchone()
    if not student:
        abort(404)
    history = db.execute(
        """SELECT a.*, t.name AS teacher_name, sub.name AS subject_name, cl.name AS class_name
           FROM attendance a JOIN teachers t ON t.id=a.teacher_id
           JOIN subjects sub ON sub.id=a.subject_id JOIN classes cl ON cl.id=a.class_id
           WHERE a.student_id=? ORDER BY a.marked_at DESC""", (student_id,)
    ).fetchall()
    return render_template("admin_student_detail.html", student=student, history=history)


@app.post("/admin/students/<int:student_id>/toggle")
@role_required("admin")
def admin_toggle_student(student_id):
    db = get_db()
    row = db.execute("SELECT is_active FROM students WHERE id=?", (student_id,)).fetchone()
    if not row:
        abort(404)
    new_status = 0 if row["is_active"] else 1
    db.execute("UPDATE students SET is_active=? WHERE id=?", (new_status, student_id))
    db.commit()
    flash("Student account activated." if new_status else "Student account deactivated.", "success")
    return redirect(url_for("admin_students"))


@app.get("/admin/academics")
@role_required("admin")
def admin_academics():
    db = get_db()
    return render_template("admin_academics.html", subjects=db.execute("SELECT * FROM subjects ORDER BY name").fetchall(), classes=db.execute("SELECT * FROM classes ORDER BY name").fetchall())


@app.post("/admin/subjects/add")
@role_required("admin")
def admin_add_subject():
    name = request.form.get("name", "").strip()
    code = request.form.get("code", "").strip() or None
    if not name:
        flash("Subject name is required.", "error")
    else:
        try:
            db = get_db()
            db.execute("INSERT INTO subjects(name,code) VALUES(?,?)", (name, code))
            db.commit()
            flash("Subject added.", "success")
        except sqlite3.IntegrityError:
            flash("Subject name or code already exists.", "error")
    return redirect(url_for("admin_academics"))


@app.post("/admin/classes/add")
@role_required("admin")
def admin_add_class():
    name = request.form.get("name", "").strip()
    if not name:
        flash("Class/section name is required.", "error")
    else:
        try:
            db = get_db()
            db.execute("INSERT INTO classes(name) VALUES(?)", (name,))
            db.commit()
            flash("Class/section added.", "success")
        except sqlite3.IntegrityError:
            flash("That class/section already exists.", "error")
    return redirect(url_for("admin_academics"))


@app.post("/admin/subjects/<int:item_id>/delete")
@role_required("admin")
def admin_delete_subject(item_id):
    db = get_db()
    try:
        db.execute("DELETE FROM subjects WHERE id=?", (item_id,))
        db.commit()
        flash("Subject deleted if it was not in use.", "success")
    except sqlite3.IntegrityError:
        flash("This subject is linked to attendance history and cannot be deleted.", "error")
    return redirect(url_for("admin_academics"))


@app.post("/admin/classes/<int:item_id>/delete")
@role_required("admin")
def admin_delete_class(item_id):
    db = get_db()
    try:
        db.execute("DELETE FROM classes WHERE id=?", (item_id,))
        db.commit()
        flash("Class/section deleted if it was not in use.", "success")
    except sqlite3.IntegrityError:
        flash("This class/section is linked to attendance history and cannot be deleted.", "error")
    return redirect(url_for("admin_academics"))


@app.route("/admin/settings", methods=["GET", "POST"])
@role_required("admin")
def admin_settings():
    db = get_db()
    settings = db.execute("SELECT * FROM college_settings WHERE id=1").fetchone()
    if request.method == "POST":
        lat = parse_finite_float(request.form.get("latitude"))
        lon = parse_finite_float(request.form.get("longitude"))
        radius = parse_finite_float(request.form.get("radius_m", "15"))
        if (lat is None or lon is None or radius is None
                or not (-90 <= lat <= 90 and -180 <= lon <= 180 and 5 <= radius <= 1000)):
            flash("Enter valid latitude, longitude, and radius values. Radius must be between 5 and 1,000 metres.", "error")
        else:
            db.execute("UPDATE college_settings SET latitude=?,longitude=?,radius_m=?,updated_at=? WHERE id=1", (lat, lon, radius, iso_now()))
            db.commit()
            flash("College GPS location and radius saved.", "success")
            return redirect(url_for("admin_settings"))
    return render_template("admin_settings.html", settings=settings)


@app.get("/admin/reports")
@role_required("admin")
def admin_reports():
    rows = get_report_rows(role="admin", filters=request.args)
    return render_template("reports.html", rows=rows, title="College Attendance Reports", export_endpoint="admin_report_export")


@app.get("/admin/reports/export/<fmt>")
@role_required("admin")
def admin_report_export(fmt):
    rows = get_report_rows(role="admin", filters=request.args)
    return export_report(rows, fmt, "college_attendance_report")


@app.post("/admin/logout")
@role_required("admin")
def admin_logout():
    session.clear()
    flash("You have been signed out.", "success")
    return redirect(url_for("index"))


# -----------------------------------------------------------------------------
# Reports and exports shared by teacher/admin
# -----------------------------------------------------------------------------
def get_report_rows(role: str, user_id: int | None = None, filters=None):
    filters = filters or {}
    clauses, params = [], []
    if role == "teacher":
        clauses.append("a.teacher_id=?")
        params.append(user_id)
    for field, column in (("student", "st.name"), ("roll", "st.roll_number"), ("subject", "sub.name"), ("class_name", "cl.name"), ("teacher", "t.name")):
        value = (filters.get(field, "") or "").strip()
        if value:
            clauses.append(f"{column} LIKE ?")
            params.append(f"%{value}%")
    date_from = (filters.get("date_from", "") or "").strip()
    date_to = (filters.get("date_to", "") or "").strip()
    if date_from:
        clauses.append("date(a.marked_at) >= date(?)")
        params.append(date_from)
    if date_to:
        clauses.append("date(a.marked_at) <= date(?)")
        params.append(date_to)
    sql = """SELECT a.*, st.name AS student_name, st.roll_number, st.course, t.name AS teacher_name,
             sub.name AS subject_name, cl.name AS class_name
             FROM attendance a JOIN students st ON st.id=a.student_id JOIN teachers t ON t.id=a.teacher_id
             JOIN subjects sub ON sub.id=a.subject_id JOIN classes cl ON cl.id=a.class_id"""
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY a.marked_at DESC LIMIT 5000"
    return get_db().execute(sql, params).fetchall()


def export_report(rows, fmt: str, filename: str):
    columns = ["student_name", "roll_number", "course", "teacher_name", "subject_name", "class_name", "marked_at", "status", "distance_m", "accuracy_m"]
    headings = ["Student", "Roll Number", "Course", "Teacher", "Subject", "Class/Section", "Attendance Time", "Status", "Distance (m)", "GPS Accuracy (m)"]
    if fmt == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(headings)
        for row in rows:
            writer.writerow([row[c] if row[c] is not None else "" for c in columns])
        data = io.BytesIO(buffer.getvalue().encode("utf-8-sig"))
        return send_file(data, mimetype="text/csv", as_attachment=True, download_name=f"{filename}.csv")
    if fmt == "pdf":
        # Load ReportLab only when PDF export is requested. Dynamic loading keeps
        # Pylance from flagging unresolved third-party import sources when VS Code
        # has not yet selected the project's virtual environment. The package is
        # still installed normally from requirements.txt and required at runtime.
        try:
            colors: Any = importlib.import_module("reportlab.lib.colors")
            pagesizes: Any = importlib.import_module("reportlab.lib.pagesizes")
            style_module: Any = importlib.import_module("reportlab.lib.styles")
            platypus: Any = importlib.import_module("reportlab.platypus")
            units: Any = importlib.import_module("reportlab.lib.units")
        except ModuleNotFoundError:
            return render_template(
                "error.html", code=503,
                message="PDF export is unavailable because ReportLab is not installed. Run INSTALL_AND_RUN.bat to install the project requirements."
            ), 503

        landscape = getattr(pagesizes, "landscape")
        page_a4 = getattr(pagesizes, "A4")
        get_sample_style_sheet = getattr(style_module, "getSampleStyleSheet")
        simple_doc_template = getattr(platypus, "SimpleDocTemplate")
        table_class = getattr(platypus, "Table")
        table_style = getattr(platypus, "TableStyle")
        paragraph = getattr(platypus, "Paragraph")
        spacer = getattr(platypus, "Spacer")
        millimetres = getattr(units, "mm")

        buffer = io.BytesIO()
        doc = simple_doc_template(
            buffer, pagesize=landscape(page_a4),
            rightMargin=10 * millimetres, leftMargin=10 * millimetres,
            topMargin=12 * millimetres, bottomMargin=12 * millimetres
        )
        styles = get_sample_style_sheet()
        table_data: list[list[Any]] = [
            [paragraph(str(header), styles["BodyText"]) for header in headings]
        ]
        for row in rows:
            table_data.append([str(row[column] if row[column] is not None else "")[:60] for column in columns])
        if len(table_data) == 1:
            table_data.append(["No attendance records found."] + [""] * (len(headings) - 1))

        table = table_class(table_data, repeatRows=1)
        table.setStyle(table_style([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f3558")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#d8e0ea")),
            ("FONTSIZE", (0, 0), (-1, -1), 7),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f3f6fa")]),
            ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        story: list[Any] = [
            paragraph("Smart QR Attendance - Attendance Report", styles["Title"]),
            spacer(1, 5 * millimetres),
            table,
        ]
        doc.build(story)
        buffer.seek(0)
        return send_file(buffer, mimetype="application/pdf", as_attachment=True, download_name=f"{filename}.pdf")
    abort(404)


@app.errorhandler(400)
def bad_request(error):
    return render_template("error.html", code=400, message=getattr(error, "description", "Bad request.")), 400


@app.errorhandler(403)
def forbidden(error):
    return render_template("error.html", code=403, message="You do not have permission to access this page."), 403


@app.errorhandler(404)
def not_found(error):
    return render_template("error.html", code=404, message="The page you requested could not be found."), 404


# Initialize safely on both direct execution and WSGI import. Existing rows are retained.
init_db()
if app.config.get("APP_ENV") in {"production", "prod"} and app.config.get("OTP_DELIVERY_MODE") != "smtp":
    app.logger.warning("Production should set OTP_DELIVERY_MODE=smtp and valid SMTP credentials.")

if __name__ == "__main__":
    if "--init-db" in sys.argv:
        print(f"Database initialized at: {app.config['DATABASE']}")
        raise SystemExit(0)
    if "--create-admin" in sys.argv:
        with app.app_context():
            db = get_db()
            if db.execute("SELECT COUNT(*) AS n FROM admins").fetchone()["n"]:
                print("An administrator account already exists. Use /login/admin.")
                raise SystemExit(1)
            admin_id = input("Choose Admin ID (at least 4 characters): ").strip()
            password = getpass.getpass("Choose Admin password (at least 8 characters): ")
            confirm = getpass.getpass("Confirm Admin password: ")
            if len(admin_id) < 4 or not password_is_valid(password) or password != confirm:
                print("Invalid Admin ID or passwords do not match / are too short.")
                raise SystemExit(1)
            db.execute("INSERT INTO admins(admin_id,password_hash,created_at) VALUES(?,?,?)", (admin_id, generate_password_hash(password), iso_now()))
            db.commit()
            print("Administrator account created. Sign in at http://127.0.0.1:5000/login/admin")
        raise SystemExit(0)
    print("Smart QR Attendance is starting. Open http://127.0.0.1:5000")
    print("For first-time administrator setup, open http://127.0.0.1:5000/admin/setup")
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5000")), debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")
