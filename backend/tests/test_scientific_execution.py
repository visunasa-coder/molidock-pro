import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import ScientificResourceLease
from app.services.scientific_execution import run_isolated_scientific_task


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return engine, Session(engine)


def test_worker_allowlist_rejects_unapproved_operation_before_process_start():
    with pytest.raises(HTTPException) as error:
        run_isolated_scientific_task("python", {}, {"memory_limit_bytes": 1024**3}, timeout_seconds=5)
    assert error.value.status_code == 422


def test_worker_refuses_to_bypass_an_active_docking_lease():
    from datetime import datetime, timezone

    engine, db = _session()
    db.add(ScientificResourceLease(slot_name="heavy", job_id="active-docking-job", updated_at=datetime.now(timezone.utc)))
    db.commit()
    with pytest.raises(HTTPException) as error:
        run_isolated_scientific_task("mm_minimize", {}, {"memory_limit_bytes": 1024**3}, timeout_seconds=5, db=db)
    assert error.value.status_code == 409
    assert db.get(ScientificResourceLease, "heavy").job_id == "active-docking-job"
    db.close()
    engine.dispose()


def test_real_mm_worker_is_contained_and_releases_persistent_lease():
    engine, db = _session()
    budget = {"admitted": True, "available_ram_bytes": 4 * 1024**3, "memory_limit_bytes": 1024**3}
    result = run_isolated_scientific_task(
        "mm_minimize",
        {"smiles": "CCO", "force_field_name": "MMFF94", "seed": 17, "max_iterations": 100, "budget": budget},
        budget,
        timeout_seconds=60,
        db=db,
    )
    assert result["converged"] is True
    assert result["execution"]["isolated_process"] is True
    assert result["execution"]["memory_enforcement"] in {"windows_job_object", "posix_rlimit_as"}
    assert db.get(ScientificResourceLease, "heavy").job_id is None
    db.close()
    engine.dispose()
