"""Application configuration loaded strictly from environment / .env."""

from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_ENV_FILE = BACKEND_DIR / ".env"


class Settings(BaseSettings):
    """Central settings for the unified EV FleetOS backend."""

    model_config = SettingsConfigDict(
        env_file=str(DEFAULT_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "EV FleetOS Backend"
    app_env: str = "development"
    debug: bool = True
    auto_init_db: bool = True
    auto_seed_on_startup: bool = False
    allow_extension_auto_manager: bool = True

    database_url: str = Field(
        default=f"sqlite:///{(BACKEND_DIR / 'evfleetos.db').as_posix()}"
    )

    jwt_secret_key: str = Field(min_length=16)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 720

    ed25519_private_key_b64: Optional[str] = None
    ed25519_public_key_b64: Optional[str] = None
    ed25519_private_key_file: str = str((BACKEND_DIR / ".keys" / "ed25519_private.key").as_posix())
    qr_default_ttl_hours: int = Field(default=720, ge=1, le=8760)

    bot_service_api_key: Optional[str] = None
    bot_internal_secret: Optional[str] = None
    whatsapp_bot_url: str = "http://127.0.0.1:3100"
    bot_webhook_telegram_url: Optional[str] = None
    bot_webhook_whatsapp_url: Optional[str] = None
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173,http://127.0.0.1:4173,http://localhost:3000,http://localhost"

    # Optimization multi-objective weights & physics factors
    opt_weight_energy_cost: float = Field(default=1.0, ge=0)
    opt_weight_degradation: float = Field(default=12.0, ge=0)
    opt_weight_peak_power: float = Field(default=0.6, ge=0)
    opt_weight_late_penalty: float = Field(default=500.0, ge=0)
    energy_load_factor: float = Field(default=0.25, ge=0, le=2.0)
    energy_grade_factor: float = Field(default=1.8, ge=0, le=20.0)

    # Optional external route matrix providers (always falls back to DB cache)
    ors_api_key: Optional[str] = None
    osrm_base_url: str = "https://router.project-osrm.org"

    @field_validator("cors_origins")
    @classmethod
    def normalize_cors(cls, value: str) -> str:
        return value.strip()

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance loaded from env/.env."""
    return Settings()
