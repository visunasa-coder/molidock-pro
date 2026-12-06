"""Conservative application-wide storage accounting for managed storage roots."""

from __future__ import annotations

import os
import shutil
from collections import defaultdict
from pathlib import Path

GIB = 1024**3
AUTHORIZED_ADDITIONAL_BYTES = 60 * GIB
PROTECTED_FREE_BYTES = 50 * GIB
MIB = 1024**2
OPERATION_STORAGE_LIMITS = {
    "default": {"max_bytes": None, "minimum_free_bytes": PROTECTED_FREE_BYTES},
    "lightweight_source_changes": {"max_bytes": 100 * MIB, "minimum_free_bytes": 20 * GIB},
    "bounded_online_retrieval": {"max_bytes": 100 * MIB, "minimum_free_bytes": 20 * GIB},
    "focused_regression_tests": {"max_bytes": 500 * MIB, "minimum_free_bytes": 20 * GIB},
    "application_database_maintenance": {"max_bytes": 250 * MIB, "minimum_free_bytes": 20 * GIB},
    "frontend_build": {"max_bytes": GIB, "minimum_free_bytes": 30 * GIB},
    "broad_regression_tests": {"max_bytes": 2 * GIB, "minimum_free_bytes": 30 * GIB},
    "heavy_scientific_computation": {"max_bytes": None, "minimum_free_bytes": 60 * GIB},
}


def _tree_usage(root: Path) -> tuple[int, dict[str, int], int]:
    """Count regular files without following symlinks; tolerate concurrent file changes."""
    total = 0
    by_category: dict[str, int] = defaultdict(int)
    file_count = 0
    if not root.exists():
        return 0, {}, 0
    for current, directories, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        directories[:] = [name for name in directories if not (current_path / name).is_symlink()]
        for name in files:
            path = current_path / name
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                size = path.stat().st_size
            except OSError:
                continue
            total += size
            file_count += 1
            relative = path.relative_to(root)
            by_category[relative.parts[0] if len(relative.parts) > 1 else "root"] += size
    return total, dict(sorted(by_category.items())), file_count


def _active_storage_reservations(database_url: str | None) -> int:
    if not database_url:
        return 0
    try:
        from sqlalchemy import func, inspect, select
        from sqlalchemy.exc import SQLAlchemyError
        from app.config import get_settings
        from app.database import SessionLocal
        from app.models import ScientificStorageReservation, StorageWriteReservation

        if get_settings().database_url != database_url:
            return 0
        with SessionLocal() as db:
            inspector = inspect(db.get_bind())
            total = 0
            if inspector.has_table(ScientificStorageReservation.__tablename__):
                total += int(db.scalar(select(func.coalesce(func.sum(ScientificStorageReservation.reserved_bytes), 0))) or 0)
            if inspector.has_table(StorageWriteReservation.__tablename__):
                from datetime import datetime, timezone
                total += int(db.scalar(select(func.coalesce(func.sum(StorageWriteReservation.reserved_bytes), 0)).where(
                    StorageWriteReservation.expires_at > datetime.now(timezone.utc),
                )) or 0)
            return total
    except (ImportError, SQLAlchemyError, OSError, ValueError):
        return 0


def _active_write_reservations(database_url: str | None, *, owner_id: int | None = None, retention_mode: str | None = None) -> int:
    if not database_url:
        return 0
    try:
        from datetime import datetime, timezone
        from sqlalchemy import func, inspect, select
        from sqlalchemy.exc import SQLAlchemyError
        from app.config import get_settings
        from app.database import SessionLocal
        from app.models import StorageWriteReservation

        if get_settings().database_url != database_url:
            return 0
        with SessionLocal() as db:
            if not inspect(db.get_bind()).has_table(StorageWriteReservation.__tablename__):
                return 0
            statement = select(func.coalesce(func.sum(StorageWriteReservation.reserved_bytes), 0)).where(
                StorageWriteReservation.expires_at > datetime.now(timezone.utc),
            )
            if owner_id is not None:
                statement = statement.where(StorageWriteReservation.owner_id == owner_id)
            if retention_mode is not None:
                statement = statement.where(StorageWriteReservation.retention_mode == retention_mode)
            return int(db.scalar(statement) or 0)
    except (ImportError, SQLAlchemyError, OSError, ValueError):
        return 0


def storage_snapshot(
    storage_root: Path,
    *,
    database_url: str | None = None,
    minimum_free_reserve_bytes: int = PROTECTED_FREE_BYTES,
) -> dict:
    if isinstance(minimum_free_reserve_bytes, bool) or not isinstance(minimum_free_reserve_bytes, int) or minimum_free_reserve_bytes < 0:
        raise ValueError("Minimum free-space reserve must be a nonnegative byte count.")
    root = storage_root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    used, by_category, file_count = _tree_usage(root)
    disk = shutil.disk_usage(root)
    volume_free = {str(root.anchor or root): disk.free}
    sqlite_bytes = 0
    database_scope = "external database size is not locally measurable"
    if database_url:
        try:
            from sqlalchemy.engine import make_url

            url = make_url(database_url)
            if url.drivername.startswith("sqlite") and url.database and url.database != ":memory:":
                database_path = Path(url.database)
                if not database_path.is_absolute():
                    database_path = Path.cwd() / database_path
                database_path = database_path.resolve()
                try:
                    database_path.relative_to(root)
                    database_scope = "SQLite database is already included under configured application storage"
                except ValueError:
                    try:
                        database_disk = shutil.disk_usage(database_path.parent)
                        volume_key = str(database_path.anchor or database_path.parent)
                        volume_free[volume_key] = min(volume_free.get(volume_key, database_disk.free), database_disk.free)
                    except OSError:
                        pass
                    for candidate in (database_path, Path(f"{database_path}-wal"), Path(f"{database_path}-shm")):
                        try:
                            if candidate.is_file() and not candidate.is_symlink():
                                sqlite_bytes += candidate.stat().st_size
                        except OSError:
                            continue
                    database_scope = "SQLite database and WAL/SHM sidecars are included; PostgreSQL remote storage cannot be measured here"
        except (ValueError, OSError):
            database_scope = "database path could not be measured"
    reserved = _active_storage_reservations(database_url)
    accounted = used + sqlite_bytes + reserved
    authorized_remaining = max(0, AUTHORIZED_ADDITIONAL_BYTES - accounted)
    disk_headroom = min((max(0, free - reserved - minimum_free_reserve_bytes) for free in volume_free.values()), default=0)
    return {
        "storage_root": str(root), "managed_bytes": used, "accounted_bytes": accounted,
        "sqlite_database_bytes": sqlite_bytes, "reserved_bytes": reserved,
        "database_scope": database_scope, "managed_file_count": file_count,
        "by_category_bytes": by_category, "volume_free_bytes": disk.free, "volume_total_bytes": disk.total,
        "relevant_volume_free_bytes": volume_free,
        "protected_free_reserve_bytes": minimum_free_reserve_bytes,
        "authorized_additional_budget_bytes": AUTHORIZED_ADDITIONAL_BYTES,
        "effective_admission_headroom_bytes": min(disk_headroom, authorized_remaining),
        "accounting_scope": "regular files under configured application storage, active scientific job/write reservations, plus local SQLite file and sidecars where configured; symlinks excluded",
    }


def require_storage_capacity(
    storage_root: Path,
    estimated_bytes: int,
    *,
    database_url: str | None = None,
    operation: str = "default",
) -> dict:
    if isinstance(estimated_bytes, bool) or not isinstance(estimated_bytes, int) or estimated_bytes < 0:
        return {"admitted": False, "reason": "invalid_storage_estimate"}
    limits = OPERATION_STORAGE_LIMITS.get(operation)
    if limits is None:
        return {"admitted": False, "reason": "unknown_storage_operation"}
    maximum = limits["max_bytes"]
    if maximum is not None and estimated_bytes > maximum:
        return {"admitted": False, "reason": "operation_storage_limit_exceeded", "operation": operation,
                "maximum_operation_bytes": maximum, "estimated_storage_bytes": estimated_bytes}
    snapshot = storage_snapshot(storage_root, database_url=database_url,
                                minimum_free_reserve_bytes=limits["minimum_free_bytes"])
    headroom = snapshot["effective_admission_headroom_bytes"]
    if estimated_bytes > headroom:
        return {"admitted": False, "reason": "storage_budget_exceeded", "operation": operation, "storage_headroom_bytes": headroom,
                "accounted_bytes": snapshot["accounted_bytes"]}
    return {"admitted": True, "operation": operation, "minimum_free_reserve_bytes": limits["minimum_free_bytes"], "storage_headroom_bytes": headroom,
            "estimated_storage_bytes": estimated_bytes, "accounted_bytes": snapshot["accounted_bytes"]}
