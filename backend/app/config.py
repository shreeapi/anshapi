from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "production"  # "production" | "development" | "test"
    public_url: str = "https://anshapi.tech"
    database_url: str = "postgresql+asyncpg://anshapi:anshapi@db:5432/anshapi"
    redis_url: str = "redis://redis:6379/0"

    secret_key: str = ""        # HMAC for CSRF and OTP hashing
    encryption_key: str = ""    # Fernet key for provider secrets and TOTP seeds

    turnstile_site_key: str = ""
    turnstile_secret: str = ""

    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    mail_from: str = "AnshAPI <no-reply@anshapi.tech>"
    allowed_email_domains: str = "gmail.com"

    shreepay_url: str = "https://shreepay-api.anshapi.tech"
    shreepay_api_key: str = ""

    avatar_dir: str = "/data/avatars"
    static_dir: str = "/srv/static"
    trust_proxy: bool = True

    session_days: int = 14
    topup_min_paise: int = 1_000            # Rs 10
    topup_max_paise: int = 50_000_00        # Rs 50,000
    withdraw_min_paise: int = 500_00        # Rs 500
    default_commission_bps: int = 1500      # 15%

    ip_rate_per_min: int = 300
    user_rate_per_min: int = 600
    api_rate_per_min: int = 3000
    upstream_timeout_s: float = 20.0
    max_request_bytes: int = 1_000_000
    max_response_bytes: int = 5_000_000

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def email_domains(self) -> set[str]:
        return {d.strip().lower() for d in self.allowed_email_domains.split(",") if d.strip()}

    @model_validator(mode="after")
    def _require_secrets(self):
        if not self.is_production:
            return self
        missing = [
            n for n in ("secret_key", "encryption_key", "turnstile_secret", "turnstile_site_key",
                        "smtp_host", "shreepay_api_key")
            if not getattr(self, n)
        ]
        if missing:
            raise ValueError("Missing required production settings: " + ", ".join(m.upper() for m in missing))
        if len(self.secret_key) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters")
        if not self.public_url.startswith("https://"):
            raise ValueError("PUBLIC_URL must be https in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
