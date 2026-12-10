"""
Application settings.

All configuration is read from environment variables (or a `.env` file) via
pydantic-settings. Nothing secret is ever hard-coded here: every secret field
has no default (or a clearly-unsafe dev default that `validate_production`
rejects), so a misconfigured production deploy fails fast at startup.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Look for .env in the project root first, then /backend.
        env_file=(PROJECT_ROOT / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---- General -------------------------------------------------------
    app_name: str = "HR Management System"
    environment: Literal["development", "test", "staging", "production"] = "development"
    debug: bool = False
    api_prefix: str = "/api/v1"
    # Public URL of the app (used in email links). FastAPI serves the plain
    # HTML/CSS/JS frontend from `frontend_dir` at "/", so this is the API's URL.
    frontend_url: str = "http://localhost:8000"
    frontend_dir: Path = PROJECT_ROOT / "frontend"

    # ---- Database ------------------------------------------------------
    # SQLite by default (zero setup); use PostgreSQL in production.
    database_url: str = "sqlite:///./hrms_dev.db"
    db_echo: bool = False

    @field_validator("database_url")
    @classmethod
    def _anchor_sqlite_path(cls, v: str) -> str:
        """Make relative SQLite paths relative to /backend, not the current
        folder - so the same DB is used whichever folder you start from."""
        prefix = "sqlite:///"
        if v.startswith(prefix) and not v.startswith(prefix + "/") and ":memory:" not in v:
            rel = v[len(prefix):]
            if not Path(rel).is_absolute():
                return prefix + (BACKEND_DIR / rel).resolve().as_posix()
        return v

    # ---- Auth / JWT ----------------------------------------------------
    jwt_secret_key: str = Field(..., min_length=32)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7
    password_reset_expire_minutes: int = 30
    max_failed_login_attempts: int = 5
    account_lockout_minutes: int = 15
    bcrypt_rounds: int = 12
    # Refresh-token cookie. `secure` must be true behind HTTPS in production.
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "strict"

    # ---- Field encryption (Aadhaar, PAN, bank, salary) -----------------
    # A url-safe base64 Fernet key. Generate with:
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    # Supports key rotation: comma-separate keys, newest first.
    field_encryption_keys: str = Field(...)

    # ---- CORS / rate limiting -----------------------------------------
    cors_origins: str = "http://localhost:8000"
    rate_limit_enabled: bool = True
    rate_limit_default: str = "300/minute"  # per signed-in person (per IP address before sign-in)
    rate_limit_login: str = "10/minute"
    rate_limit_storage_uri: str = "memory://"  # use redis://... in multi-instance deploys

    # ---- Email (SMTP) --------------------------------------------------
    smtp_enabled: bool = False
    smtp_host: str = "localhost"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = True
    smtp_from_email: str = "no-reply@example.com"
    smtp_from_name: str = "HR Management System"

    # ---- Document storage ---------------------------------------------
    upload_dir: Path = BACKEND_DIR / "storage" / "documents"
    max_upload_size_mb: int = 10
    max_json_kb: int = 1024  # largest request that is not a file upload
    model_dir: Path = BACKEND_DIR / "storage" / "models"  # trained analytics models (joblib files)
    allowed_upload_extensions: str = "pdf,png,jpg,jpeg,doc,docx,xls,xlsx,csv,txt"

    # ---- LLM -----------------------------------------------------------
    llm_provider: Literal["openai", "claude", "ollama", "disabled"] = "disabled"
    llm_max_tokens: int = 4096
    llm_timeout_seconds: float = 120.0
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    anthropic_api_key: str = ""  # optional: the SDK also reads ANTHROPIC_API_KEY itself
    anthropic_model: str = "claude-opus-5-5"
    anthropic_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1"
    # How long Ollama keeps the model in memory after a request. Loading it again takes 30-60 s on a slow CPU.
    ollama_keep_alive: str = "30m"

    # ---- Recruitment ---------------------------------------------------
    company_name: str = "HRMS Demo Pvt Ltd"  # shown on offer letters and emails
    company_address: str = "Mumbai, Maharashtra, India"
    interview_timezone: str = "Asia/Kolkata"  # working hours & invite times
    interview_day_start: str = "09:30"
    interview_day_end: str = "18:30"
    # Optional calendar availability checks - leave blank to disable.
    google_service_account_file: str = ""  # path to a service-account JSON with domain-wide delegation
    google_calendar_subject: str = ""  # a Workspace user the service account acts as
    ms_tenant_id: str = ""  # Microsoft Graph app (client-credentials) for getSchedule
    ms_client_id: str = ""
    ms_client_secret: str = ""
    ms_organizer_email: str = ""  # mailbox used to call getSchedule

    # ---- Onboarding ----------------------------------------------------
    # Full path to tesseract.exe for OCR of scanned ID documents. Blank = look on PATH;
    # if Tesseract isn't installed, images are flagged "OCR not available - verify manually".
    tesseract_cmd: str = ""
    ocr_languages: str = "eng"  # Tesseract language codes, e.g. "eng+hin"

    # ---- Attendance devices (optional) ------------------------------------
    zk_device_ip: str = ""  # ZKTeco biometric device; blank = import CSV/Excel only
    zk_device_port: int = 4370
    zk_device_password: int = 0

    # ---- Logging -------------------------------------------------------
    log_level: str = "INFO"
    log_dir: Path = BACKEND_DIR / "logs"
    log_retention_days: int = 30
    log_json: bool = True

    # ---- Backups -------------------------------------------------------
    backup_dir: Path = PROJECT_ROOT / "backups"
    backup_retention_days: int = 14
    pg_bin_dir: str = ""  # folder containing pg_dump/pg_restore if not on PATH

    # ---- Derived helpers ----------------------------------------------
    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def allowed_extensions(self) -> set[str]:
        return {e.strip().lower().lstrip(".") for e in self.allowed_upload_extensions.split(",") if e.strip()}

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def max_json_bytes(self) -> int:
        return self.max_json_kb * 1024

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @field_validator("jwt_secret_key")
    @classmethod
    def _reject_placeholder_secret(cls, v: str) -> str:
        if v.lower().startswith("change-me"):
            # Allowed in dev so the app boots from .env.example, but flagged.
            import warnings

            warnings.warn("JWT_SECRET_KEY is still the placeholder value - set a real secret.", stacklevel=2)
        return v

    def validate_production(self) -> None:
        """Hard-fail on unsafe settings when running in production."""
        problems = []
        if self.jwt_secret_key.lower().startswith("change-me"):
            problems.append("JWT_SECRET_KEY is a placeholder")
        if not self.cookie_secure:
            problems.append("COOKIE_SECURE must be true")
        if self.debug:
            problems.append("DEBUG must be false")
        if "*" in self.cors_origin_list:
            problems.append("CORS_ORIGINS must not be '*'")
        if self.database_url.startswith("sqlite"):
            problems.append("DATABASE_URL must be PostgreSQL (SQLite is for local use only)")
        if problems:
            raise RuntimeError("Unsafe production configuration: " + "; ".join(problems))


@lru_cache
def get_settings() -> Settings:
    """Cached settings singleton. Tests override env vars before first call."""
    return Settings()  # type: ignore[call-arg]


settings = get_settings()
