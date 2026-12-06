import os
import shutil
from pathlib import Path
from typing import Literal

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, Depends, Response
from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.database import Base, engine
from app.deps import get_current_user, require_platform_admin
from app.models import User
from app.services.engine_registry import get_engine_registry
from app.services.scientific_capability_registry import scientific_capability_registry
from app.services.scientific_workspace_registry import scientific_workspace_registry
from app.services.resource_manager import resource_snapshot


router = APIRouter(tags=["health"])


@router.get("/health/resources")
def scientific_resources(
    mode: Literal["balanced", "performance"] = "balanced", _user: User = Depends(get_current_user)
) -> dict:
    """Authenticated resource telemetry and conservative advisory budgets."""
    return resource_snapshot(get_settings(), mode)


def _expected_migration_heads() -> set[str]:
    backend_root = Path(__file__).resolve().parents[2]
    config = Config(str(backend_root / "alembic.ini"))
    return set(ScriptDirectory.from_config(config).get_heads())


@router.get("/health")
def health() -> dict:
    """Minimal unauthenticated liveness response; avoid leaking internals."""
    return {"status": "ok"}


@router.get("/health/capabilities")
def scientific_capabilities(_user: User = Depends(get_current_user)) -> dict:
    """Researcher-facing scientific capabilities without private runtime diagnostics."""
    settings = get_settings()
    registry = get_engine_registry(settings)
    engine_status = {item["id"]: item for item in registry["engines"]}
    preparation_status = {item["id"]: item for item in registry["preparation_tools"]}
    vina_info = engine_status.get("autodock_vina", {})
    vina_available = bool(vina_info.get("version_verified", vina_info.get("available")))
    vina_execution_verified = bool(vina_info.get("execution_verified"))
    obabel_available = bool(preparation_status.get("openbabel", {}).get("conversion_execution_supported"))
    configured_receptor_tool = bool(
        settings.prepare_receptor_binary
        and shutil.which(settings.prepare_receptor_binary)
    )

    if configured_receptor_tool:
        receptor_method = "configured_tool"
    elif obabel_available:
        receptor_method = "openbabel_fallback"
    else:
        receptor_method = "pdbqt_upload_only"

    scientific_registry = scientific_capability_registry(settings, registry)
    if not getattr(settings, "release_rdplmi_enabled", True):
        scientific_registry["operations"] = [
            operation for operation in scientific_registry.get("operations", [])
            if not str(operation.get("id", "")).startswith("rdplmi_")
        ]
    workspace_registry = scientific_workspace_registry(
        scientific_registry, include_rdplmi=getattr(settings, "release_rdplmi_enabled", True),
    )
    scientific_registry.update(workspace_registry)
    return {
        "status": "ok",
        "scientific_registry": scientific_registry,
        "capabilities": {
            "receptor_preparation_available": configured_receptor_tool or obabel_available,
            "receptor_preparation_method": receptor_method,
            "docking_available": vina_available,
            "vina_execution_verified": vina_execution_verified,
            "ready_for_prepared_inputs": vina_execution_verified,
        },
        "engine_capabilities": {
            "autodock_vina": {
                "state": "execution_verified" if vina_execution_verified else "version_verified" if vina_available else vina_info.get("status", "unavailable"),
                "version_verified": vina_available,
                "execution_verified": vina_execution_verified,
                "ready_for_prepared_inputs": vina_execution_verified,
            }
        },
    }


def _readiness_details(response: Response) -> dict:
    """Detailed local checks; available only through the platform-admin route."""
    settings = get_settings()
    checks = {"database": "unavailable", "migrations": "unknown", "schema": "unknown", "storage": "unavailable"}
    schema_details = {"required_tables": len(Base.metadata.tables), "missing_tables": []}

    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            checks["database"] = "ok"
            actual_tables = set(inspect(connection).get_table_names())
            required_tables = set(Base.metadata.tables)
            missing_tables = sorted(required_tables - actual_tables)
            schema_details["missing_tables"] = missing_tables
            checks["schema"] = "ok" if not missing_tables else "incomplete"
            if not inspect(connection).has_table("alembic_version"):
                checks["migrations"] = "missing"
            else:
                actual = set(connection.execute(text("SELECT version_num FROM alembic_version")).scalars())
                checks["migrations"] = "ok" if actual == _expected_migration_heads() else "out_of_date"
    except SQLAlchemyError:
        # Keep connection details and credentials out of the health response.
        checks["database"] = "unavailable"
        if checks["migrations"] == "unknown":
            checks["migrations"] = "unavailable"
        checks["schema"] = "unavailable"
    except Exception:
        checks["migrations"] = "unavailable"
        checks["schema"] = "unavailable"

    try:
        if settings.storage_dir.is_dir() and os.access(settings.storage_dir, os.W_OK):
            checks["storage"] = "ok"
    except OSError:
        checks["storage"] = "unavailable"

    ready = all(value == "ok" for value in checks.values())
    if not ready:
        response.status_code = 503
    return {
        "status": "ready" if ready else "not_ready",
        "checks": checks,
        "schema_details": schema_details,
    }


@router.get("/ready")
def readiness(response: Response) -> dict:
    """Minimal readiness result for load balancers; component details are private."""
    details = _readiness_details(response)
    return {"status": details["status"]}


@router.get("/internal/readiness")
def internal_readiness(response: Response, _user: User = Depends(require_platform_admin)) -> dict:
    return _readiness_details(response)
