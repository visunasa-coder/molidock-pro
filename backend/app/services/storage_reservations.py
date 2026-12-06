"""Cross-worker, expiring storage reservations for bounded application writes."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Iterator
import uuid

from fastapi import HTTPException
from sqlalchemy import delete, update
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.database import SessionLocal
from app.models import StorageAdmissionMutex, StorageWriteReservation
from app.services.storage_accounting import require_storage_capacity


def reserve_managed_write(
    storage_root,
    reserved_bytes: int,
    *,
    database_url: str | None,
    owner_id: int | None = None,
    retention_mode: str | None = None,
    purpose: str = "managed-write",
    operation: str = "default",
    ttl_seconds: int = 900,
) -> str | None:
    """Admit and persist a write reservation under a singleton database mutex.

    SQLite serializes competing writers through its row update; PostgreSQL uses
    the same mutex row lock. Filesystem/disk availability remains observed rather
    than an OS quota. ``None`` means no matching configured database was supplied.
    """
    if isinstance(reserved_bytes, bool) or not isinstance(reserved_bytes, int) or reserved_bytes <= 0:
        raise HTTPException(status_code=422, detail="A positive storage reservation is required.")
    if isinstance(ttl_seconds, bool) or not 30 <= ttl_seconds <= 3600:
        raise HTTPException(status_code=422, detail="Storage reservation lifetime must be 30–3,600 seconds.")
    if retention_mode not in {None, "temporary", "cached", "archive"}:
        raise HTTPException(status_code=422, detail="Storage reservation mode is invalid.")
    if not database_url or get_settings().database_url != database_url:
        admission = require_storage_capacity(storage_root, reserved_bytes, database_url=database_url, operation=operation)
        if not admission.get("admitted"):
            raise HTTPException(status_code=507, detail="Write would exceed the storage budget or protected disk reserve.")
        return None

    now = datetime.now(timezone.utc)
    reservation_id = str(uuid.uuid4())
    try:
        with SessionLocal() as db:
            mutex = db.get(StorageAdmissionMutex, 1)
            if mutex is None:
                mutex = StorageAdmissionMutex(id=1, updated_at=now)
                db.add(mutex)
                db.flush()
            db.execute(update(StorageAdmissionMutex).where(StorageAdmissionMutex.id == 1).values(updated_at=now))
            db.flush()
            db.execute(delete(StorageWriteReservation).where(StorageWriteReservation.expires_at <= now))

            admission = require_storage_capacity(storage_root, reserved_bytes, database_url=database_url, operation=operation)
            if not admission.get("admitted"):
                db.rollback()
                raise HTTPException(status_code=507, detail="Write would exceed the storage budget or protected disk reserve.")

            row = StorageWriteReservation(
                id=reservation_id,
                owner_id=owner_id,
                retention_mode=retention_mode,
                purpose=purpose[:80],
                reserved_bytes=reserved_bytes,
                created_at=now,
                expires_at=now + timedelta(seconds=ttl_seconds),
            )
            db.add(row)
            db.commit()
    except HTTPException:
        raise
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Persistent storage admission is unavailable; apply the storage reservation migration.") from None
    return reservation_id


def lock_storage_admission(db) -> None:
    """Hold the shared storage-admission mutex until the caller commits or rolls back."""
    from sqlalchemy import inspect

    if not inspect(db.get_bind()).has_table(StorageAdmissionMutex.__tablename__):
        raise HTTPException(status_code=503, detail="Persistent storage admission requires the current database migration.")
    now = datetime.now(timezone.utc)
    mutex = db.get(StorageAdmissionMutex, 1)
    if mutex is None:
        db.add(StorageAdmissionMutex(id=1, updated_at=now))
        db.flush()
    db.execute(update(StorageAdmissionMutex).where(StorageAdmissionMutex.id == 1).values(updated_at=now))
    db.flush()


def release_managed_write(reservation_id: str | None) -> None:
    if not reservation_id:
        return
    try:
        with SessionLocal() as db:
            db.execute(delete(StorageWriteReservation).where(StorageWriteReservation.id == reservation_id))
            db.commit()
    except SQLAlchemyError:
        # The row expires automatically if a transient database failure prevents release.
        return


@contextmanager
def managed_write_reservation(
    storage_root,
    reserved_bytes: int,
    *,
    database_url: str | None,
    owner_id: int | None = None,
    retention_mode: str | None = None,
    purpose: str = "managed-write",
    operation: str = "default",
    ttl_seconds: int = 900,
) -> Iterator[str | None]:
    reservation_id = reserve_managed_write(
        storage_root, reserved_bytes, database_url=database_url, owner_id=owner_id,
        retention_mode=retention_mode, purpose=purpose, operation=operation, ttl_seconds=ttl_seconds,
    )
    try:
        yield reservation_id
    finally:
        release_managed_write(reservation_id)
