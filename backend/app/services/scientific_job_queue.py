"""Persistent, owner-scoped queue for bounded MM and QSAR operations."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import delete, func, inspect, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.models import ScientificExecutionJob, ScientificResourceLease, ScientificStorageReservation
from app.services.resource_manager import execution_budget, require_admission
from app.services.storage_accounting import require_storage_capacity
from app.services.storage_reservations import lock_storage_admission
from app.services.scientific_execution import _acquire_heavy_lease, _release_heavy_lease, run_isolated_scientific_task

MAX_PENDING_JOBS_GLOBAL = 20
MAX_PENDING_JOBS_PER_OWNER = 5
STALE_RUNNING_SECONDS = 900
_ALLOWED_OPERATIONS = {"mm_minimize", "qsar_fit"}
_JOB_STORAGE_RESERVATIONS = {"mm_minimize": 1 * 1024**2, "qsar_fit": 8 * 1024**2}


def _queue_table_available(db: Session) -> bool:
    return inspect(db.get_bind()).has_table(ScientificExecutionJob.__tablename__)


def _require_queue_table(db: Session) -> None:
    if not _queue_table_available(db):
        raise HTTPException(status_code=503, detail="Scientific execution queue requires the current database migration.")


def enqueue_scientific_job(db: Session, owner_id: int, operation: str, payload: dict) -> dict:
    _require_queue_table(db)
    if operation not in _ALLOWED_OPERATIONS:
        raise HTTPException(status_code=422, detail="Scientific job operation is not available.")
    encoded = json.dumps(payload, separators=(",", ":"), allow_nan=False)
    if len(encoded.encode("utf-8")) > 1024 * 1024:
        raise HTTPException(status_code=413, detail="Scientific job input exceeds the 1 MiB queue limit.")
    active = select(func.count()).select_from(ScientificExecutionJob).where(
        ScientificExecutionJob.status.in_(["queued", "running"])
    )
    owner_active = select(func.count()).select_from(ScientificExecutionJob).where(
        ScientificExecutionJob.owner_id == owner_id,
        ScientificExecutionJob.status.in_(["queued", "running"]),
    )
    if (db.scalar(active) or 0) >= MAX_PENDING_JOBS_GLOBAL:
        raise HTTPException(status_code=429, detail="The local scientific queue is full. Retry after active jobs finish.")
    if (db.scalar(owner_active) or 0) >= MAX_PENDING_JOBS_PER_OWNER:
        raise HTTPException(status_code=429, detail="Your scientific queue is full. Retry after one of your jobs finishes.")
    priority = payload.pop("priority", 0)
    if isinstance(priority, bool) or not isinstance(priority, int) or not 0 <= priority <= 5:
        raise HTTPException(status_code=422, detail="Scientific job priority must be from zero through five.")
    row = ScientificExecutionJob(id=str(uuid.uuid4()), owner_id=owner_id, operation=operation,
                                 priority=priority, status="queued", input_json=payload)
    db.add(row)
    db.commit()
    return job_summary(row, include_result=False)


def job_summary(row: ScientificExecutionJob, *, include_result: bool = True) -> dict:
    result = {
        "id": row.id,
        "operation": row.operation,
        "priority": row.priority,
        "status": row.status,
        "error_message": row.error_message or None,
        "cancel_requested": row.cancel_requested,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
    }
    if include_result and row.status == "completed":
        result["result"] = row.result_json
    return result


def get_scientific_job(db: Session, owner_id: int, job_id: str) -> dict:
    _require_queue_table(db)
    row = db.scalar(select(ScientificExecutionJob).where(
        ScientificExecutionJob.id == job_id,
        ScientificExecutionJob.owner_id == owner_id,
    ))
    if row is None:
        raise HTTPException(status_code=404, detail="Scientific job not found.")
    return job_summary(row)


def cancel_scientific_job(db: Session, owner_id: int, job_id: str) -> dict:
    _require_queue_table(db)
    row = db.scalar(select(ScientificExecutionJob).where(
        ScientificExecutionJob.id == job_id,
        ScientificExecutionJob.owner_id == owner_id,
    ))
    if row is None:
        raise HTTPException(status_code=404, detail="Scientific job not found.")
    if row.status == "queued":
        now = datetime.now(timezone.utc)
        row.status = "cancelled"
        row.cancel_requested = True
        row.completed_at = now
        row.updated_at = now
    elif row.status == "running":
        row.cancel_requested = True
        row.updated_at = datetime.now(timezone.utc)
    db.commit()
    return job_summary(row)


def _job_budget(operation: str, payload: dict) -> dict | None:
    budget = execution_budget(get_settings())
    if not budget.get("admitted"):
        return None
    if operation == "mm_minimize":
        try:
            from rdkit import Chem
            molecule = Chem.MolFromSmiles(str(payload.get("smiles", "")))
            atom_count = molecule.GetNumHeavyAtoms() if molecule is not None else 1
        except ImportError:
            atom_count = 1
        estimate = 256 * 1024**2 + atom_count * atom_count * 128 * 1024
        if budget.get("memory_limit_bytes", 0) < estimate:
            return None
    elif operation == "qsar_fit":
        records = payload.get("records", [])
        estimate = 128 * 1024**2 + len(records) * (2048 * 8 * 3 + len(records) * 8 * 2)
        if budget.get("memory_limit_bytes", 0) < estimate:
            return None
    else:
        return None
    settings = get_settings()
    storage_estimate = 1024 * 1024 if operation == "mm_minimize" else 8 * 1024 * 1024
    admission = require_admission(settings, storage_estimate)
    return admission if admission.get("admitted") else None


def _release_storage_reservation(db: Session, job_id: str) -> None:
    try:
        db.query(ScientificStorageReservation).filter(ScientificStorageReservation.job_id == job_id).delete(synchronize_session=False)
        db.commit()
    except Exception:
        db.rollback()


def claim_next_scientific_job(db: Session | None = None) -> str | None:
    owns_session = db is None
    db = db or SessionLocal()
    try:
        if not _queue_table_available(db):
            return None
        candidates = db.scalars(select(ScientificExecutionJob).where(
            ScientificExecutionJob.status == "queued",
            ScientificExecutionJob.cancel_requested.is_(False),
        ).order_by(ScientificExecutionJob.priority.desc(), ScientificExecutionJob.created_at).limit(MAX_PENDING_JOBS_GLOBAL)).all()
        first_waiting = None
        for row in candidates:
            if _job_budget(row.operation, row.input_json) is None:
                if first_waiting is None:
                    first_waiting = row
                continue
            job_id = row.id
            if not _acquire_heavy_lease(db, job_id):
                return None
            try:
                settings = get_settings()
                reserved_bytes = _JOB_STORAGE_RESERVATIONS[row.operation]
                lock_storage_admission(db)
                storage = require_storage_capacity(
                    settings.storage_dir, reserved_bytes, database_url=getattr(settings, "database_url", None),
                )
                if not storage.get("admitted"):
                    db.rollback()
                    _release_heavy_lease(db, job_id)
                    if first_waiting is None:
                        first_waiting = row
                    continue
                db.add(ScientificStorageReservation(
                    job_id=job_id, owner_id=row.owner_id,
                    reserved_bytes=reserved_bytes,
                ))
                db.commit()
            except Exception:
                db.rollback()
                _release_heavy_lease(db, job_id)
                raise
            now = datetime.now(timezone.utc)
            claimed = db.execute(update(ScientificExecutionJob).where(
                ScientificExecutionJob.id == job_id,
                ScientificExecutionJob.status == "queued",
                ScientificExecutionJob.cancel_requested.is_(False),
            ).values(status="running", error_message="", started_at=now, updated_at=now))
            db.commit()
            if claimed.rowcount != 1:
                _release_storage_reservation(db, job_id)
                _release_heavy_lease(db, job_id)
                return None
            return job_id
        if first_waiting is not None:
            first_waiting.error_message = "Waiting for current RAM and protected storage budgets."
            first_waiting.updated_at = datetime.now(timezone.utc)
            db.commit()
        return None
    finally:
        if owns_session:
            db.close()


def execute_scientific_job(job_id: str, db: Session | None = None) -> None:
    owns_session = db is None
    db = db or SessionLocal()
    try:
        if not _queue_table_available(db):
            return
        row = db.get(ScientificExecutionJob, job_id)
        if row is None or row.status != "running":
            _release_heavy_lease(db, job_id)
            return
        if row.cancel_requested:
            row.status = "cancelled"
            row.completed_at = datetime.now(timezone.utc)
            db.commit()
            _release_heavy_lease(db, job_id)
            return
        budget = _job_budget(row.operation, row.input_json)
        if budget is None:
            row.status = "queued"
            row.started_at = None
            row.error_message = "Waiting for current RAM and protected storage budgets."
            db.commit()
            _release_storage_reservation(db, job_id)
            _release_heavy_lease(db, job_id)
            return
        payload = row.input_json
        if row.operation == "mm_minimize":
            mm_payload = {
                "smiles": payload["smiles"],
                "force_field_name": payload["force_field"],
                "seed": payload["seed"],
                "max_iterations": payload["max_iterations"],
                "budget": budget,
            }
            result = run_isolated_scientific_task(
                "mm_minimize", mm_payload, budget, timeout_seconds=600,
                db=db, job_id=job_id, lease_already_claimed=True,
            )
            result["resource_assessment"]["os_memory_limit_applied"] = True
            result["resource_assessment"]["estimated_peak_ram_bytes"] = 256 * 1024**2 + result["atom_count_heavy"] ** 2 * 128 * 1024
            result["method"]["limitations"] = result["method"]["limitations"].replace(
                "in-process memory use is estimated but not hard-limited.",
                "the isolated worker is subject to an OS memory ceiling; CPU scheduling quotas remain platform-dependent.",
            )
        elif row.operation == "qsar_fit":
            from app.services.qsar import fit_qsar_model
            result = fit_qsar_model(
                db, row.owner_id,
                name=payload["name"], endpoint=payload["endpoint"], records=payload["records"],
                dataset_source=payload["dataset_source"], source_license=payload["source_license"],
                _lease_already_claimed=True, _job_id=job_id,
            )
        else:
            raise ValueError("Queued scientific operation is not allowlisted.")
        db.expire_all()
        row = db.get(ScientificExecutionJob, job_id)
        if row is None:
            return
        if row.cancel_requested:
            row.status = "cancelled"
            row.result_json = None
            row.error_message = "Cancellation was requested; scientific output was discarded."
        else:
            row.status = "completed"
            row.result_json = result
            row.error_message = ""
        row.completed_at = datetime.now(timezone.utc)
        row.updated_at = row.completed_at
        db.commit()
    except HTTPException as exc:
        db.rollback()
        row = db.get(ScientificExecutionJob, job_id)
        if row is not None:
            row.status = "cancelled" if exc.status_code == 409 or row.cancel_requested else "failed"
            row.error_message = "Job cancelled by researcher." if row.status == "cancelled" else str(exc.detail)[:1000]
            row.completed_at = datetime.now(timezone.utc)
            row.updated_at = row.completed_at
            db.commit()
    except Exception:
        db.rollback()
        row = db.get(ScientificExecutionJob, job_id)
        if row is not None:
            row.status = "failed"
            row.error_message = "Scientific worker failed; inspect the local service log for operational details."
            row.completed_at = datetime.now(timezone.utc)
            row.updated_at = row.completed_at
            db.commit()
    finally:
        _release_storage_reservation(db, job_id)
        _release_heavy_lease(db, job_id)
        if owns_session:
            db.close()


def recover_scientific_jobs_once(now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=STALE_RUNNING_SECONDS)
    db = SessionLocal()
    try:
        if not _queue_table_available(db):
            return {"stale_jobs_failed": 0, "terminal_jobs_deleted": 0, "queue_schema": "migration_required"}
        stale_ids = list(db.scalars(select(ScientificExecutionJob.id).where(
            ScientificExecutionJob.status == "running",
            ScientificExecutionJob.updated_at < cutoff,
        )).all())
        if stale_ids:
            db.execute(update(ScientificExecutionJob).where(
                ScientificExecutionJob.id.in_(stale_ids),
                ScientificExecutionJob.status == "running",
                ScientificExecutionJob.updated_at < cutoff,
            ).values(status="failed", error_message="Worker heartbeat expired; retry this scientific job.", completed_at=now, updated_at=now))
            db.execute(update(ScientificResourceLease).where(
                ScientificResourceLease.slot_name == "heavy",
                ScientificResourceLease.job_id.in_(stale_ids),
            ).values(job_id=None, updated_at=now))
            db.execute(delete(ScientificStorageReservation).where(
                ScientificStorageReservation.job_id.in_(stale_ids),
            ))
            db.commit()
        return {"stale_jobs_failed": len(stale_ids), "terminal_jobs_deleted": 0}
    finally:
        db.close()


def request_shutdown_cancellation() -> int:
    """Ask locally running isolated scientific children to stop during graceful shutdown."""
    db = SessionLocal()
    try:
        if not _queue_table_available(db):
            return 0
        now = datetime.now(timezone.utc)
        result = db.execute(update(ScientificExecutionJob).where(
            ScientificExecutionJob.status == "running",
        ).values(cancel_requested=True, updated_at=now))
        db.commit()
        return int(result.rowcount or 0)
    finally:
        db.close()
