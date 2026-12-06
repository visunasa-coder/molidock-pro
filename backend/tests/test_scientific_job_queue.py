from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import ScientificExecutionJob, ScientificResourceLease, ScientificStorageReservation, StorageAdmissionMutex, User
from app.services import scientific_job_queue as queue


def _db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = Session(engine, expire_on_commit=False)
    owner = User(email="queue-owner@example.test", password_hash="x")
    other = User(email="queue-other@example.test", password_hash="x")
    db.add_all([owner, other])
    db.commit()
    return engine, db, owner.id, other.id


def test_queue_jobs_are_persistent_owner_scoped_and_cancellable():
    engine, db, owner_id, other_id = _db()
    try:
        queued = queue.enqueue_scientific_job(db, owner_id, "mm_minimize", {
            "smiles": "CCO", "force_field": "MMFF94", "seed": 17, "max_iterations": 100,
        })
        row = db.get(ScientificExecutionJob, queued["id"])
        assert row.status == "queued"
        assert queue.get_scientific_job(db, owner_id, row.id)["status"] == "queued"
        with pytest.raises(HTTPException) as error:
            queue.get_scientific_job(db, other_id, row.id)
        assert error.value.status_code == 404
        cancelled = queue.cancel_scientific_job(db, owner_id, row.id)
        assert cancelled["status"] == "cancelled"
        assert cancelled["cancel_requested"] is True
    finally:
        db.close()
        engine.dispose()


def test_queue_claim_executes_real_mm_and_releases_shared_lease(monkeypatch):
    engine, db, owner_id, _ = _db()
    budget = {"admitted": True, "available_ram_bytes": 4 * 1024**3, "memory_limit_bytes": 1024**3}
    monkeypatch.setattr(queue, "_job_budget", lambda operation, payload: budget)
    try:
        submitted = queue.enqueue_scientific_job(db, owner_id, "mm_minimize", {
            "smiles": "CCO", "force_field": "MMFF94", "seed": 17, "max_iterations": 100,
        })
        job_id = queue.claim_next_scientific_job(db)
        assert job_id == submitted["id"]
        reservation = db.get(ScientificStorageReservation, job_id)
        assert reservation is not None and reservation.reserved_bytes > 0
        queue.execute_scientific_job(job_id, db)
        row = db.get(ScientificExecutionJob, job_id)
        assert row.status == "completed", row.error_message
        assert row.result_json["converged"] is True
        assert row.result_json["execution"]["isolated_process"] is True
        assert db.get(ScientificResourceLease, "heavy").job_id is None
        assert db.get(ScientificStorageReservation, job_id) is None
    finally:
        db.close()
        engine.dispose()


def test_worker_failure_becomes_terminal_and_releases_lease(monkeypatch):
    engine, db, owner_id, _ = _db()
    budget = {"admitted": True, "available_ram_bytes": 4 * 1024**3, "memory_limit_bytes": 1024**3}
    monkeypatch.setattr(queue, "_job_budget", lambda operation, payload: budget)
    monkeypatch.setattr(queue, "run_isolated_scientific_task", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("fixture")))
    try:
        submitted = queue.enqueue_scientific_job(db, owner_id, "mm_minimize", {
            "smiles": "CCO", "force_field": "MMFF94", "seed": 17, "max_iterations": 100,
        })
        job_id = queue.claim_next_scientific_job(db)
        queue.execute_scientific_job(job_id, db)
        assert db.get(ScientificExecutionJob, job_id).status == "failed"
        assert db.get(ScientificResourceLease, "heavy").job_id is None
        assert db.get(ScientificStorageReservation, job_id) is None
    finally:
        db.close()
        engine.dispose()

def test_queue_claim_prefers_priority_without_starving_admissible_work(monkeypatch):
    engine, db, owner_id, _ = _db()
    admitted = {"admitted": True, "available_ram_bytes": 4 * 1024**3, "memory_limit_bytes": 1024**3}
    monkeypatch.setattr(queue, "_job_budget", lambda operation, payload: None if payload.get("blocked") else admitted)
    storage_checks = []
    monkeypatch.setattr(queue, "require_storage_capacity", lambda *_args, **_kwargs: storage_checks.append(True) or {"admitted": True})
    try:
        blocked = queue.enqueue_scientific_job(db, owner_id, "mm_minimize", {
            "smiles": "CCO", "force_field": "MMFF94", "seed": 17, "max_iterations": 100,
            "priority": 5, "blocked": True,
        })
        later = queue.enqueue_scientific_job(db, owner_id, "mm_minimize", {
            "smiles": "CCO", "force_field": "MMFF94", "seed": 17, "max_iterations": 100,
            "priority": 1,
        })
        assert queue.claim_next_scientific_job(db) == later["id"]
        assert db.get(ScientificExecutionJob, blocked["id"]).status == "queued"
        assert db.get(StorageAdmissionMutex, 1) is not None
        assert len(storage_checks) == 1
    finally:
        db.close()
        engine.dispose()


def test_queue_storage_denial_releases_heavy_lease_and_keeps_job_queued(monkeypatch):
    engine, db, owner_id, _ = _db()
    budget = {"admitted": True, "available_ram_bytes": 4 * 1024**3, "memory_limit_bytes": 1024**3}
    monkeypatch.setattr(queue, "_job_budget", lambda *_args: budget)
    monkeypatch.setattr(queue, "require_storage_capacity", lambda *_args, **_kwargs: {
        "admitted": False, "reason": "storage_budget_exceeded",
    })
    try:
        submitted = queue.enqueue_scientific_job(db, owner_id, "mm_minimize", {
            "smiles": "CCO", "force_field": "MMFF94", "seed": 17, "max_iterations": 100,
        })
        assert queue.claim_next_scientific_job(db) is None
        assert db.get(ScientificExecutionJob, submitted["id"]).status == "queued"
        assert db.get(ScientificResourceLease, "heavy").job_id is None
        assert db.get(ScientificStorageReservation, submitted["id"]) is None
    finally:
        db.close()
        engine.dispose()
