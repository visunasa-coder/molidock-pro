from pathlib import Path
import asyncio
from contextlib import contextmanager
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import StorageWriteReservation
from app.services import storage_accounting, storage_reservations
from app.services import files
from fastapi import UploadFile


def test_persistent_write_reservations_serialize_budget_and_release(tmp_path: Path, monkeypatch):
    database_path = tmp_path / "reservations.sqlite"
    database_url = f"sqlite:///{database_path.as_posix()}"
    engine = create_engine(database_url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    settings = type("Settings", (), {"database_url": database_url})()
    monkeypatch.setattr(storage_reservations, "SessionLocal", factory)
    monkeypatch.setattr("app.database.SessionLocal", factory)
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    monkeypatch.setattr(storage_reservations, "get_settings", lambda: settings)

    def bounded_capacity(_root, requested, *, database_url=None, operation="default"):
        already_reserved = storage_accounting._active_storage_reservations(database_url)
        return {"admitted": already_reserved + requested <= 100, "storage_headroom_bytes": max(0, 100 - already_reserved)}

    monkeypatch.setattr(storage_reservations, "require_storage_capacity", bounded_capacity)
    storage_root = tmp_path / "storage"
    first = storage_reservations.reserve_managed_write(storage_root, 60, database_url=database_url, purpose="record")
    assert first
    with pytest.raises(HTTPException) as rejected:
        storage_reservations.reserve_managed_write(storage_root, 60, database_url=database_url, purpose="concurrent-record")
    assert rejected.value.status_code == 507
    assert storage_accounting._active_storage_reservations(database_url) == 60
    with factory() as db:
        row = db.get(StorageWriteReservation, first)
        assert row is not None and row.reserved_bytes == 60

    storage_reservations.release_managed_write(first)
    assert storage_accounting._active_storage_reservations(database_url) == 0
    engine.dispose()


def test_managed_upload_holds_and_releases_persistent_reservation(tmp_path: Path, monkeypatch):
    database_path = tmp_path / "upload-reservations.sqlite"
    database_url = f"sqlite:///{database_path.as_posix()}"
    engine = create_engine(database_url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    storage_root = tmp_path / "storage"
    settings = SimpleNamespace(
        database_url=database_url, storage_dir=storage_root,
        upload_limit_bytes=1024, max_upload_mb=1,
    )
    monkeypatch.setattr("app.database.SessionLocal", factory)
    monkeypatch.setattr(storage_reservations, "SessionLocal", factory)
    monkeypatch.setattr(storage_reservations, "get_settings", lambda: settings)
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    monkeypatch.setattr(files, "get_settings", lambda: settings)
    monkeypatch.setattr(storage_reservations, "require_storage_capacity", lambda *_args, **_kwargs: {"admitted": True})
    original_reservation = files.managed_write_reservation
    held = []

    @contextmanager
    def observe_reservation(*args, **kwargs):
        with original_reservation(*args, **kwargs) as reservation_id:
            held.append(storage_accounting._active_storage_reservations(database_url))
            yield reservation_id

    monkeypatch.setattr(files, "managed_write_reservation", observe_reservation)
    payload = b"bounded PDB structure"
    stored = asyncio.run(files.persist_upload(
        UploadFile(filename="sample.pdb", file=BytesIO(payload)), storage_root / "uploads", {".pdb"},
    ))
    assert stored.path.read_bytes() == payload
    assert held == [len(payload)]
    assert storage_accounting._active_storage_reservations(database_url) == 0
    engine.dispose()
