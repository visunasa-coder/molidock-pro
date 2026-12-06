from functools import lru_cache
from decimal import Decimal
import os
from pathlib import Path
import secrets
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def default_environment() -> str:
    return "production" if os.getenv("RENDER") or os.getenv("RENDER_SERVICE_ID") else "development"


def default_secret_key() -> str:
    return secrets.token_urlsafe(48)


def is_https_origin(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and bool(parsed.hostname)
        and "*" not in parsed.hostname
        and parsed.username is None
        and parsed.password is None
        and parsed.path == ""
        and not parsed.query
        and not parsed.fragment
        and (port is None or 1 <= port <= 65535)
    )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    app_name: str = "MoliDock Pro API"
    environment: str = Field(default_factory=default_environment)
    api_base_url: str = "http://127.0.0.1:8010"
    frontend_base_url: str = "http://127.0.0.1:5180"

    database_url: str = "sqlite:///./molidock.db"
    storage_dir: Path = Path("storage")
    # Optional operator-selected, read-only natural-product catalog. Never point
    # this at the active application database; the adapter opens it in SQLite
    # read-only mode and does not copy or migrate records.
    coconut_catalog_path: Path | None = None
    scientific_data_mode: Literal["ONLINE_ONLY", "SERVER_HOSTED"] = "ONLINE_ONLY"
    # RDPLMI remains enabled for development compatibility but is disabled by
    # default for production unless the release operator explicitly opts in.
    release_rdplmi_enabled: bool = True
    cors_origins: str = "http://127.0.0.1:5180,http://localhost:5180"

    # Comma-separated database user IDs provisioned by the platform operator.
    # Never grant platform privileges from registration or organization roles.
    platform_admin_user_ids: str = ""

    secret_key: str = Field(
        default_factory=default_secret_key,
        min_length=24,
        description="JWT signing key. Set explicitly in production for stable sessions.",
    )
    access_token_expire_minutes: int = Field(default=60 * 24, gt=0, le=60 * 24 * 30)

    max_upload_mb: int = Field(default=75, gt=0)
    max_parallel_cpu: int = Field(default=4, ge=1, le=256)
    max_concurrent_docking_jobs: int = Field(default=2, ge=1, le=64)
    job_timeout_seconds: int = Field(default=60 * 60 * 3, gt=0, le=60 * 60 * 24)
    converter_timeout_seconds: int = Field(default=300, gt=0, le=60 * 60)

    vina_binary: str = "vina"
    obabel_binary: str = "obabel"
    prepare_receptor_binary: str = ""
    allow_demo_docking: bool = Field(
        default=False,
        description="Deprecated compatibility setting. Synthetic docking output is disabled unconditionally.",
    )

    iedb_tools_base_url: str = "https://tools-cluster-interface.iedb.org/tools_api"
    iedb_timeout_seconds: int = Field(default=90, gt=0, le=600)
    iedb_max_predictions: int = Field(default=20_000, gt=0)
    iedb_result_limit: int = Field(default=500, gt=0)
    vaccine_max_sequence_aa: int = Field(default=5_000, gt=0)

    ncbi_base_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    ncbi_blast_url: str = "https://blast.ncbi.nlm.nih.gov/Blast.cgi"
    ncbi_tool: str = "MoliDockPro"
    ncbi_email: str = ""
    ncbi_api_key: str = ""
    ncbi_timeout_seconds: int = Field(default=60, gt=0, le=600)

    free_monthly_jobs: int = Field(default=5, ge=0)
    pro_monthly_jobs: int = Field(default=100, ge=0)
    lab_monthly_jobs: int = Field(default=1000, ge=0)

    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_pro_price_id: str = ""
    stripe_lab_price_id: str = ""

    ai_provider: str = Field(default="offline", max_length=40)
    ai_base_url: str = Field(default="", max_length=500)
    ai_api_key: str = Field(default="", max_length=4000, repr=False)
    ai_model: str = Field(default="", max_length=120)
    ai_timeout_seconds: int = Field(default=30, gt=0, le=120)
    ai_cost_input_usd_per_million_tokens: Decimal | None = Field(default=None, ge=0, le=100000, decimal_places=6)
    ai_cost_output_usd_per_million_tokens: Decimal | None = Field(default=None, ge=0, le=100000, decimal_places=6)
    ai_max_monthly_requests_free: int = Field(default=25, ge=0, le=10000)
    ai_max_monthly_requests_pro: int = Field(default=500, ge=0, le=100000)
    ai_max_monthly_requests_lab: int = Field(default=2000, ge=0, le=500000)

    @field_validator("storage_dir", mode="before")
    @classmethod
    def normalize_storage_dir(cls, value: str | Path) -> Path:
        return Path(value).expanduser()

    @model_validator(mode="after")
    def validate_production_origins(self) -> "Settings":
        if self.environment.lower() in {"production", "prod"} and "release_rdplmi_enabled" not in self.model_fields_set:
            self.release_rdplmi_enabled = False
        # The legacy path is intentionally ignored during ordinary online-only
        # operation, even if COCONUT_CATALOG_PATH remains in the environment.
        if self.scientific_data_mode == "ONLINE_ONLY":
            self.coconut_catalog_path = None
        if self.environment.lower() not in {"production", "prod"}:
            return self
        for setting_name, value in (
            ("API_BASE_URL", self.api_base_url),
            ("FRONTEND_BASE_URL", self.frontend_base_url),
        ):
            if not is_https_origin(value):
                raise ValueError(f"Production {setting_name} must be an explicit HTTPS origin.")
        origins = self.cors_origin_list
        if not origins:
            raise ValueError("Production requires at least one explicit HTTPS CORS origin.")
        for origin in origins:
            if origin == "*" or not is_https_origin(origin):
                raise ValueError("Production CORS origins must be explicit HTTPS origins without paths or credentials.")
        return self

    @property
    def server_coconut_catalog_path(self) -> Path | None:
        if self.scientific_data_mode != "SERVER_HOSTED":
            return None
        return self.coconut_catalog_path

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def upload_limit_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if (
        settings.environment.lower() in {"production", "prod"}
        and settings.database_url.lower().startswith("sqlite:")
    ):
        raise RuntimeError(
            "Production requires DATABASE_URL to point to PostgreSQL. "
            "SQLite is supported for local development only."
        )
    if (
        settings.environment.lower() in {"production", "prod"}
        and "secret_key" not in settings.model_fields_set
    ):
        raise RuntimeError("Production requires an explicitly configured, stable SECRET_KEY.")
    settings.storage_dir.mkdir(parents=True, exist_ok=True)
    (settings.storage_dir / "jobs").mkdir(parents=True, exist_ok=True)
    return settings
