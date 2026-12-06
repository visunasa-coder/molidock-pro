from app.config import Settings, get_settings
from pydantic import ValidationError
import pytest


def test_render_defaults_to_production(monkeypatch) -> None:
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("CORS_ORIGINS", "https://molidock-pro.vercel.app")
    monkeypatch.setenv("API_BASE_URL", "https://molidock-pro-1.onrender.com")
    monkeypatch.setenv("FRONTEND_BASE_URL", "https://molidock-pro.vercel.app")

    settings = Settings(_env_file=None)

    assert settings.environment == "production"


def test_generated_secret_is_unpredictable(monkeypatch) -> None:
    monkeypatch.delenv("SECRET_KEY", raising=False)

    first = Settings(_env_file=None)
    second = Settings(_env_file=None)

    assert len(first.secret_key) >= 48
    assert first.secret_key != second.secret_key


def test_runtime_limits_reject_invalid_values() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, max_parallel_cpu=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, max_concurrent_docking_jobs=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, job_timeout_seconds=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, converter_timeout_seconds=0)


def test_development_defaults_match_documented_vite_and_api_ports() -> None:
    settings = Settings(_env_file=None)
    assert settings.api_base_url == "http://127.0.0.1:8010"
    assert settings.frontend_base_url == "http://127.0.0.1:5180"
    assert settings.cors_origin_list == ["http://127.0.0.1:5180", "http://localhost:5180"]


def test_online_only_ignores_legacy_coconut_catalog_environment(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("COCONUT_CATALOG_PATH", str(tmp_path / "legacy.sqlite"))
    settings = Settings(_env_file=None)
    assert settings.scientific_data_mode == "ONLINE_ONLY"
    assert settings.coconut_catalog_path is None
    assert settings.server_coconut_catalog_path is None


def test_server_hosted_catalog_requires_explicit_future_mode(tmp_path) -> None:
    settings = Settings(_env_file=None, scientific_data_mode="SERVER_HOSTED", coconut_catalog_path=tmp_path / "server.sqlite")
    assert settings.server_coconut_catalog_path == tmp_path / "server.sqlite"


def test_ai_token_cost_rates_are_optional_and_bounded() -> None:
    from decimal import Decimal

    defaults = Settings(_env_file=None)
    assert defaults.ai_cost_input_usd_per_million_tokens is None
    assert defaults.ai_cost_output_usd_per_million_tokens is None
    configured = Settings(
        _env_file=None,
        ai_cost_input_usd_per_million_tokens="2.500000",
        ai_cost_output_usd_per_million_tokens="10.000000",
    )
    assert configured.ai_cost_input_usd_per_million_tokens == Decimal("2.500000")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, ai_cost_input_usd_per_million_tokens="-0.01")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, ai_cost_output_usd_per_million_tokens="100001")


@pytest.mark.parametrize(
    "cors_origins",
    ["*", "http://molidock.example", "https://molidock.example/path", ""],
)
def test_production_rejects_unsafe_or_missing_cors_origins(cors_origins: str) -> None:
    with pytest.raises(ValidationError, match="Production"):
        Settings(
            _env_file=None,
            environment="production",
            api_base_url="https://api.example.org",
            frontend_base_url="https://app.example.org",
            cors_origins=cors_origins,
        )


def test_production_accepts_explicit_https_cors_origins() -> None:
    settings = Settings(
        _env_file=None,
        environment="production",
        api_base_url="https://api.example.org",
        frontend_base_url="https://app.example.org",
        cors_origins="https://molidock-pro.vercel.app, https://research.example.org:8443",
    )

    assert settings.cors_origin_list == [
        "https://molidock-pro.vercel.app",
        "https://research.example.org:8443",
    ]


def test_rdplmi_is_disabled_by_default_in_production_but_can_be_explicitly_enabled() -> None:
    common = {
        "_env_file": None,
        "environment": "production",
        "api_base_url": "https://api.example.org",
        "frontend_base_url": "https://app.example.org",
        "cors_origins": "https://app.example.org",
    }
    assert Settings(**common).release_rdplmi_enabled is False
    assert Settings(**common, release_rdplmi_enabled=True).release_rdplmi_enabled is True
    assert Settings(_env_file=None, environment="development").release_rdplmi_enabled is True


@pytest.mark.parametrize("setting_name", ["api_base_url", "frontend_base_url"])
def test_production_requires_https_public_application_urls(setting_name: str) -> None:
    values = {
        "_env_file": None,
        "environment": "production",
        "api_base_url": "https://api.example.org",
        "frontend_base_url": "https://app.example.org",
        "cors_origins": "https://app.example.org",
    }
    values[setting_name] = "http://example.org"

    with pytest.raises(ValidationError, match="HTTPS origin"):
        Settings(**values)


def test_production_runtime_requires_explicit_secret(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:pass@localhost/molidock_test")
    monkeypatch.setenv("CORS_ORIGINS", "https://molidock-pro.vercel.app")
    monkeypatch.setenv("API_BASE_URL", "https://molidock-pro-1.onrender.com")
    monkeypatch.setenv("FRONTEND_BASE_URL", "https://molidock-pro.vercel.app")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "storage"))
    monkeypatch.delenv("SECRET_KEY", raising=False)
    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="explicitly configured"):
            get_settings()
    finally:
        get_settings.cache_clear()
