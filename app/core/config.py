import base64
from functools import lru_cache
from urllib.parse import urlsplit

from pydantic import AwareDatetime, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,  # a failed boot must not print secret values
    )

    # Database
    database_url: str

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # RabbitMQ
    rabbitmq_url: str = "amqp://guest:guest@localhost:5672/"

    # Elasticsearch
    elasticsearch_url: str = "http://localhost:9200"

    # App
    app_secret_key: str
    app_env: str = "development"
    log_level: str = "INFO"
    allowed_origins: list[str] = ["http://localhost:3000"]

    # DB pool
    db_pool_size: int = 10
    db_max_overflow: int = 20

    # Observability
    structlog_json: bool = False
    slow_query_ms: int = 200

    # Headers
    request_id_header: str = "X-Request-ID"
    tenant_header: str = "X-Tenant-Slug"

    # Outbox retention
    outbox_retention_days: int = 90

    # Notifications (Phase 3). 'null' = no delivery (v1 default); 'log' = structlog;
    # 'smtp' (email only) = real delivery through the SMTP_* relay below.
    notify_email_provider: str = "null"
    notify_sms_provider: str = "null"
    # Only these event codes may really leave as email (JSON array in the env).
    # Everything else keeps its in-app notice only.
    notify_email_event_codes: list[str] = [
        "password_reset",
        "staff_set_password",
        "member_set_password",
        "member_email_changed",
        "loan_repayment_receipt",
        "savings_deposit_receipt",
        "savings_withdrawal_receipt",
    ]
    # Notices created before this moment are never emailed, so turning SMTP on
    # cannot flush a backlog. ISO 8601 with offset; required for 'smtp'.
    notify_email_start_at: AwareDatetime | None = None
    smtp_host: str = ""
    smtp_port: int = 587  # 465 = implicit TLS; any other port = STARTTLS
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_timeout_seconds: float = 10.0
    email_from: str = ""
    # Where the portal lives; links in emails are built from this and never
    # from a request's Host header. https required except on localhost.
    portal_base_url: str = ""

    # Platform auth
    platform_auth_mode: str = "jwt"  # "stub" | "jwt" — stub requires explicit opt-in
    platform_bootstrap_email: str = ""
    platform_bootstrap_full_name: str = "Platform Admin"

    # Tenant auth
    tenant_auth_mode: str = "jwt"  # "stub" | "jwt" — stub requires explicit opt-in

    # Member auth (Phase 4a — member self-service portal)
    member_auth_mode: str = "jwt"  # "stub" | "jwt" — stub requires explicit opt-in

    # JWT signing key infrastructure
    jwt_kek: str = ""  # base64-encoded 32-byte key-encryption-key; required when auth_mode=jwt
    jwt_key_rotation_days: int = 90
    jwt_access_ttl_seconds: int = 900             # 15 min
    jwt_refresh_ttl_platform_seconds: int = 3600  # 1 h
    jwt_refresh_ttl_tenant_seconds: int = 28800   # 8 h
    jwt_refresh_ttl_member_seconds: int = 28800   # 8 h

    # Impersonation
    impersonation_max_minutes: int = 30  # max duration of a single impersonation session

    # Password policy
    auth_password_min_length: int = 12  # characters; no complexity rules in v1

    # Lockout policy
    auth_lockout_threshold: int = 5          # failed attempts before lockout
    auth_lockout_window_minutes: int = 15    # sliding window for counting attempts
    auth_lockout_duration_minutes: int = 30  # how long the account stays locked

    # Rate limiting (Phase 6)
    rate_limit_enabled: bool = True
    # Trust X-Forwarded-For for client IP derivation. Only safe when a
    # trusted reverse proxy (e.g. Caddy) is guaranteed to set/overwrite this
    # header — never trust it directly from the internet.
    rate_limit_trusted_proxy: bool = True

    # Tenant offboarding & retention (Phase 7) — days spent in each lifecycle
    # state before the daily beat advances it. Per-tenant deviation only via
    # tenants.retention_hold_until.
    offboarding_read_only_days: int = 7      # cancelled → read_only
    offboarding_archive_days: int = 83       # read_only → archived
    offboarding_hard_delete_days: int = 2555  # archived → hard_deleted (~7y)

    @field_validator("jwt_kek")
    @classmethod
    def validate_jwt_kek(cls, v: str) -> str:
        if not v:
            return v  # empty is permitted at field level; model validator enforces presence
        try:
            decoded = base64.b64decode(v, validate=True)
        except Exception:
            raise ValueError("JWT_KEK must be valid base64") from None
        if len(decoded) != 32:
            raise ValueError(
                f"JWT_KEK must decode to exactly 32 bytes; got {len(decoded)}"
            )
        return v

    @field_validator("notify_email_event_codes")
    @classmethod
    def validate_email_event_codes(cls, v: list[str]) -> list[str]:
        from app.core.notifications.catalog import BY_CODE  # noqa: PLC0415

        unknown = sorted(set(v) - set(BY_CODE))
        if unknown:
            raise ValueError(f"Unknown NOTIFY_EMAIL_EVENT_CODES: {', '.join(unknown)}")
        return v

    @field_validator("portal_base_url")
    @classmethod
    def validate_portal_base_url(cls, v: str) -> str:
        if not v:
            return v
        parts = urlsplit(v)
        local = parts.hostname in ("localhost", "127.0.0.1", "::1")
        if not parts.hostname or not (
            parts.scheme == "https" or (parts.scheme == "http" and local)
        ):
            raise ValueError("PORTAL_BASE_URL must be an https:// address")
        if parts.query or parts.fragment or parts.username:
            raise ValueError("PORTAL_BASE_URL must be a plain address")
        return v.rstrip("/")

    @model_validator(mode="after")
    def validate_smtp_settings(self) -> "Settings":
        """Fail at boot, not on the first receipt, when SMTP is half-configured."""
        if self.notify_email_provider != "smtp":
            return self
        required = {
            "SMTP_HOST": self.smtp_host,
            "SMTP_USERNAME": self.smtp_username,
            "SMTP_PASSWORD": self.smtp_password.get_secret_value(),
            "EMAIL_FROM": self.email_from,
            "NOTIFY_EMAIL_START_AT": self.notify_email_start_at,
        }
        from app.core.notifications.send_time import REQUIRED  # noqa: PLC0415

        if REQUIRED & set(self.notify_email_event_codes):
            required["PORTAL_BASE_URL"] = self.portal_base_url
        missing = [name for name, value in required.items() if not value]
        if missing:
            raise ValueError(
                f"NOTIFY_EMAIL_PROVIDER=smtp also needs: {', '.join(missing)}"
            )
        return self

    @model_validator(mode="after")
    def validate_kek_required_for_jwt_mode(self) -> "Settings":
        """Require a non-empty JWT_KEK whenever either auth mode is 'jwt'.

        The field-level validator (validate_jwt_kek) already enforces that if
        jwt_kek is non-empty it must be valid base64 of exactly 32 bytes. This
        model-level validator enforces that it is non-empty when needed.

        Generate a key:
            python -c "import os, base64; print(base64.b64encode(os.urandom(32)).decode())"
        """
        if (
            self.platform_auth_mode == "jwt"
            or self.tenant_auth_mode == "jwt"
            or self.member_auth_mode == "jwt"
        ) and not self.jwt_kek:
            raise ValueError(
                "JWT_KEK must be set when PLATFORM_AUTH_MODE, TENANT_AUTH_MODE, "
                "or MEMBER_AUTH_MODE is 'jwt'. "
                "Generate with: "
                "python -c \"import os,base64; print(base64.b64encode(os.urandom(32)).decode())\""
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
