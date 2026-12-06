from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import Response
from sqlalchemy import create_engine, text

from app.routers import health
from app.database import Base
from test_api_security import ASGIClient


def _migration_head() -> str:
    backend_root = Path(health.__file__).resolve().parents[2]
    config = Config(str(backend_root / "alembic.ini"))
    return ScriptDirectory.from_config(config).get_current_head()


def test_readiness_requires_current_migration_head_and_writable_storage(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'ready.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        connection.execute(text("INSERT INTO alembic_version (version_num) VALUES (:head)"), {"head": _migration_head()})
    monkeypatch.setattr(health, "engine", engine)
    monkeypatch.setattr(health, "get_settings", lambda: type("Settings", (), {"storage_dir": tmp_path})())

    response = Response()
    try:
        result = health._readiness_details(response)
        assert response.status_code == 200
        assert result == {
            "status": "ready",
            "checks": {"database": "ok", "migrations": "ok", "schema": "ok", "storage": "ok"},
            "schema_details": {"required_tables": len(Base.metadata.tables), "missing_tables": []},
        }
    finally:
        engine.dispose()


def test_readiness_api_returns_http_503_for_unmigrated_database(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'api-not-migrated.sqlite').as_posix()}")
    monkeypatch.setattr(health, "engine", engine)
    monkeypatch.setattr(health, "get_settings", lambda: type("Settings", (), {"storage_dir": tmp_path})())
    try:
        with ASGIClient() as client:
            response = client.get("/ready")
        assert response.status_code == 503
        assert response.json() == {"status": "not_ready"}
    finally:
        engine.dispose()


def test_readiness_fails_closed_when_schema_is_missing_or_stale(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'not-migrated.sqlite').as_posix()}")
    monkeypatch.setattr(health, "engine", engine)
    monkeypatch.setattr(health, "get_settings", lambda: type("Settings", (), {"storage_dir": tmp_path})())

    response = Response()
    try:
        result = health._readiness_details(response)
        assert response.status_code == 503
        assert result["status"] == "not_ready"
        assert result["checks"] == {"database": "ok", "migrations": "missing", "schema": "incomplete", "storage": "ok"}
        assert "users" in result["schema_details"]["missing_tables"]
    finally:
        engine.dispose()


def test_readiness_fails_when_migration_revision_is_stale(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'stale.sqlite').as_posix()}")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        connection.execute(text("INSERT INTO alembic_version (version_num) VALUES ('old-revision')"))
    monkeypatch.setattr(health, "engine", engine)
    monkeypatch.setattr(health, "get_settings", lambda: type("Settings", (), {"storage_dir": tmp_path})())

    response = Response()
    try:
        result = health._readiness_details(response)
        assert response.status_code == 503
        assert result["checks"] == {"database": "ok", "migrations": "out_of_date", "schema": "incomplete", "storage": "ok"}
    finally:
        engine.dispose()


def test_readiness_fails_when_database_cannot_be_reached(tmp_path, monkeypatch):
    class UnavailableEngine:
        def connect(self):
            raise RuntimeError("database unavailable")

    monkeypatch.setattr(health, "engine", UnavailableEngine())
    monkeypatch.setattr(health, "get_settings", lambda: type("Settings", (), {"storage_dir": tmp_path})())

    response = Response()
    result = health._readiness_details(response)
    assert response.status_code == 503
    assert result == {
        "status": "not_ready",
        "checks": {"database": "unavailable", "migrations": "unavailable", "schema": "unavailable", "storage": "ok"},
        "schema_details": {"required_tables": len(Base.metadata.tables), "missing_tables": []},
    }


def test_startup_disables_background_workers_when_readiness_fails(tmp_path, monkeypatch):
    from app import main

    monkeypatch.setattr(main, "settings", type("Settings", (), {"storage_dir": tmp_path / "storage"})())
    monkeypatch.setattr(main.health, "_readiness_details", lambda _response: {
        "status": "not_ready",
        "checks": {"database": "ok", "migrations": "ok", "schema": "incomplete", "storage": "ok"},
    })

    assert main.startup() is False
    assert (tmp_path / "storage").is_dir()


def test_capabilities_reports_version_and_worker_execution_as_separate_states(tmp_path, monkeypatch):
    settings = type("Settings", (), {
        "environment": "development",
        "prepare_receptor_binary": "",
        "storage_dir": tmp_path,
    })()
    monkeypatch.setattr(health, "get_settings", lambda: settings)
    monkeypatch.setattr(health, "get_engine_registry", lambda _settings: {
        "engines": [{
            "id": "autodock_vina",
            "available": True,
            "version_verified": True,
            "execution_verified": False,
            "status": "version_verified",
        }],
        "preparation_tools": [],
    })

    before_execution = health.scientific_capabilities(_user=object())
    assert before_execution["capabilities"]["docking_available"] is True
    assert before_execution["capabilities"]["vina_execution_verified"] is False
    assert before_execution["capabilities"]["ready_for_prepared_inputs"] is False
    assert before_execution["engine_capabilities"]["autodock_vina"]["state"] == "version_verified"

    monkeypatch.setattr(health, "get_engine_registry", lambda _settings: {
        "engines": [{
            "id": "autodock_vina",
            "available": True,
            "version_verified": True,
            "execution_verified": True,
            "status": "execution_verified",
        }],
        "preparation_tools": [],
    })
    after_execution = health.scientific_capabilities(_user=object())
    assert after_execution["capabilities"]["vina_execution_verified"] is True
    assert after_execution["capabilities"]["ready_for_prepared_inputs"] is True
    assert after_execution["engine_capabilities"]["autodock_vina"]["state"] == "execution_verified"


def test_public_health_and_readiness_only_return_minimal_status(tmp_path, monkeypatch):
    from fastapi import Response

    assert health.health() == {"status": "ok"}
    engine = create_engine(f"sqlite:///{(tmp_path / 'minimal.sqlite').as_posix()}")
    monkeypatch.setattr(health, "engine", engine)
    monkeypatch.setattr(health, "get_settings", lambda: type("Settings", (), {"storage_dir": tmp_path})())
    response = Response()
    try:
        result = health.readiness(response)
        assert response.status_code == 503
        assert result == {"status": "not_ready"}
    finally:
        engine.dispose()
