"""Bounded, shell-free execution for short heavy scientific calculations."""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import DockingJob, ScientificExecutionJob, ScientificResourceLease
from app.services.resource_manager import apply_process_limits, close_process_limits, process_limit_kwargs

MAX_WORKER_INPUT_BYTES = 1024 * 1024
MAX_WORKER_OUTPUT_BYTES = 4 * 1024 * 1024
GENERIC_LEASE_STALE_MINUTES = 15
_WORKER_OPERATIONS = {"mm_minimize", "qsar_fit"}
logger = logging.getLogger(__name__)


def _acquire_heavy_lease(db: Session, worker_id: str) -> bool:
    now = datetime.now(timezone.utc)
    lease = db.get(ScientificResourceLease, "heavy")
    if lease is None:
        try:
            db.add(ScientificResourceLease(slot_name="heavy", job_id=None, updated_at=now))
            db.flush()
        except IntegrityError:
            db.rollback()
    lease = db.get(ScientificResourceLease, "heavy")
    if lease is not None and lease.job_id:
        # Docking recovery owns docking leases. Reap only stale synchronous-worker leases.
        lease_updated_at = lease.updated_at
        if lease_updated_at.tzinfo is None:
            lease_updated_at = lease_updated_at.replace(tzinfo=timezone.utc)
        if db.get(DockingJob, lease.job_id) is None and lease_updated_at < now - timedelta(minutes=GENERIC_LEASE_STALE_MINUTES):
            db.execute(update(ScientificResourceLease).where(
                ScientificResourceLease.slot_name == "heavy",
                ScientificResourceLease.job_id == lease.job_id,
            ).values(job_id=None, updated_at=now))
            db.commit()
    claimed = db.execute(update(ScientificResourceLease).where(
        ScientificResourceLease.slot_name == "heavy",
        ScientificResourceLease.job_id.is_(None),
    ).values(job_id=worker_id, updated_at=now))
    db.commit()
    return claimed.rowcount == 1


def _release_heavy_lease(db: Session, worker_id: str) -> None:
    try:
        db.execute(update(ScientificResourceLease).where(
            ScientificResourceLease.slot_name == "heavy",
            ScientificResourceLease.job_id == worker_id,
        ).values(job_id=None, updated_at=datetime.now(timezone.utc)))
        db.commit()
    except Exception:
        db.rollback()


def _terminate_worker(process: subprocess.Popen, limit_handle) -> None:
    if limit_handle is not None:
        # Closing a Job Object configured with KILL_ON_JOB_CLOSE terminates its process tree.
        close_process_limits(limit_handle)
        limit_handle = None
    if process.poll() is None:
        try:
            if os.name == "nt":
                process.kill()
            else:
                os.killpg(process.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass
        try:
            process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def run_isolated_scientific_task(
    operation: str,
    payload: dict,
    budget: dict,
    *,
    timeout_seconds: int,
    db: Session | None = None,
    job_id: str | None = None,
    lease_already_claimed: bool = False,
) -> dict:
    """Run a fixed allowlisted scientific task in a memory-contained child process.

    Persistent heavy-resource leases serialize this with docking when a DB session
    is supplied. Memory limits are enforced by Windows Job Objects or POSIX RLIMIT_AS;
    POSIX also receives a CPU-time limit. CPU thread caps remain environment hints.
    """
    if operation not in _WORKER_OPERATIONS:
        raise HTTPException(status_code=422, detail="Scientific worker operation is not allowlisted.")
    memory_limit = budget.get("memory_limit_bytes")
    if isinstance(memory_limit, bool) or not isinstance(memory_limit, int) or memory_limit <= 0:
        raise HTTPException(status_code=503, detail="A valid admitted memory budget is required for isolated execution.")
    try:
        input_text = json.dumps({"operation": operation, "payload": payload}, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="Scientific worker input is not valid finite JSON.") from None
    if len(input_text.encode("utf-8")) > MAX_WORKER_INPUT_BYTES:
        raise HTTPException(status_code=413, detail="Scientific worker input exceeds its 1 MiB bound.")

    worker_id = job_id or str(uuid.uuid4())
    owns_lease = db is not None and not lease_already_claimed
    if owns_lease and not _acquire_heavy_lease(db, worker_id):
        raise HTTPException(status_code=409, detail="Another heavy scientific job holds the shared execution lease. Retry when it finishes.")

    command = [sys.executable, "-m", "app.services.scientific_worker"]
    environment = os.environ.copy()
    for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        environment[key] = "1"
    environment["MOLIDOCK_MEMORY_ENFORCEMENT"] = "windows_job_object" if os.name == "nt" else "posix_rlimit_as"
    backend_root = Path(__file__).resolve().parents[2]
    process = None
    limit_handle = None
    started = time.monotonic()
    try:
        kwargs = process_limit_kwargs(memory_limit, cpu_seconds=max(30, timeout_seconds))
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        process = subprocess.Popen(
            command,
            cwd=backend_root,
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            close_fds=True,
            start_new_session=os.name != "nt",
            creationflags=creationflags,
            **kwargs,
        )
        if os.name == "nt":
            limit_handle = apply_process_limits(process, memory_limit)
            if limit_handle is None:
                raise OSError("Windows worker could not be assigned to a memory-limited Job Object.")
        deadline = started + timeout_seconds
        stdout = stderr = ""
        pending_input = input_text
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(command, timeout_seconds)
            try:
                stdout, stderr = process.communicate(input=pending_input, timeout=min(1.0, remaining))
                break
            except subprocess.TimeoutExpired:
                pending_input = None
                if db is not None and job_id:
                    db.expire_all()
                    active_job = db.get(ScientificExecutionJob, job_id)
                    if active_job is None or active_job.cancel_requested or active_job.status == "cancelled":
                        raise HTTPException(status_code=409, detail="Scientific job cancellation was requested.")
                    active_job.updated_at = datetime.now(timezone.utc)
                    db.execute(update(ScientificResourceLease).where(
                        ScientificResourceLease.slot_name == "heavy",
                        ScientificResourceLease.job_id == job_id,
                    ).values(updated_at=datetime.now(timezone.utc)))
                    db.commit()
        elapsed = round(time.monotonic() - started, 3)
        if len(stdout.encode("utf-8")) > MAX_WORKER_OUTPUT_BYTES:
            raise HTTPException(status_code=502, detail="Scientific worker output exceeded its 4 MiB bound.")
        if process.returncode != 0:
            # Keep provider, filesystem and dependency details out of the API response.
            logger.warning("Isolated scientific worker failed: operation=%s exit_code=%s", operation, process.returncode)
            raise HTTPException(status_code=503, detail="Isolated scientific worker exited unsuccessfully; diagnostics are not returned to the API client.")
        try:
            envelope = json.loads(stdout)
        except json.JSONDecodeError:
            raise HTTPException(status_code=502, detail="Isolated scientific worker returned invalid JSON.") from None
        if not isinstance(envelope, dict) or envelope.get("ok") is not True:
            error = envelope.get("error", {}) if isinstance(envelope, dict) else {}
            status_code = error.get("status_code", 422)
            detail = error.get("detail", "Scientific calculation failed validation.")
            if status_code not in {400, 413, 422, 503} or not isinstance(detail, str):
                status_code, detail = 503, "Isolated scientific calculation failed."
            raise HTTPException(status_code=status_code, detail=detail)
        result = envelope.get("result")
        if not isinstance(result, dict):
            raise HTTPException(status_code=502, detail="Scientific worker returned an invalid result structure.")
        result["execution"] = {
            "isolated_process": True,
            "memory_enforcement": environment["MOLIDOCK_MEMORY_ENFORCEMENT"],
            "memory_limit_bytes": memory_limit,
            "cpu_thread_environment_cap": 1,
            "cpu_time_limit_seconds": max(30, timeout_seconds) if os.name != "nt" else None,
            "wall_time_seconds": elapsed,
        }
        if limit_handle is not None:
            close_process_limits(limit_handle)
            limit_handle = None
        return result
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=408, detail="Scientific calculation exceeded its execution time limit and was terminated.") from None
    except HTTPException:
        raise
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(status_code=503, detail=f"Isolated scientific worker could not start safely ({type(exc).__name__}).") from None
    finally:
        if process is not None:
            if limit_handle is not None or process.poll() is None:
                _terminate_worker(process, limit_handle)
            elif limit_handle is not None:
                close_process_limits(limit_handle)
        if owns_lease:
            _release_heavy_lease(db, worker_id)
