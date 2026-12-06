import asyncio
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile

from app.services import files
from app.services import storage_reservations


def test_safe_filename_removes_traversal_and_unsupported_characters() -> None:
    result = files.safe_filename("../../unsafe name.pdb")
    assert ".." not in result
    assert "/" not in result and "\\" not in result
    assert result.endswith(".pdb")


def test_upload_rejects_unsupported_extension(tmp_path: Path) -> None:
    upload = UploadFile(filename="payload.exe", file=BytesIO(b"not a structure"))
    with pytest.raises(HTTPException) as error:
        asyncio.run(files.persist_upload(upload, tmp_path, {".pdb"}))
    assert error.value.status_code == 400
    assert list(tmp_path.iterdir()) == []


def test_upload_rejects_empty_content(tmp_path: Path) -> None:
    upload = UploadFile(filename="empty.pdb", file=BytesIO(b""))
    with pytest.raises(HTTPException) as error:
        asyncio.run(files.persist_upload(upload, tmp_path, {".pdb"}))
    assert error.value.status_code == 400
    assert not (tmp_path / "empty.pdb").exists()


def test_upload_with_existing_filename_preserves_existing_content(tmp_path: Path) -> None:
    existing = tmp_path / "shared.pdb"
    existing.write_bytes(b"original protein structure")
    upload = UploadFile(filename="shared.pdb", file=BytesIO(b"different ligand structure"))

    stored = asyncio.run(files.persist_upload(upload, tmp_path, {".pdb"}))

    assert stored.original_name == "shared.pdb"
    assert stored.path != existing
    assert existing.read_bytes() == b"original protein structure"
    assert stored.path.read_bytes() == b"different ligand structure"


def test_upload_open_failure_does_not_remove_existing_file(tmp_path: Path, monkeypatch) -> None:
    existing = tmp_path / "blocked.pdb"
    existing.write_bytes(b"existing content")
    original_open = Path.open

    def fail_existing_path(self, *args, **kwargs):
        if self == existing:
            raise PermissionError("simulated storage permission failure")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_existing_path)
    upload = UploadFile(filename="blocked.pdb", file=BytesIO(b"new content"))
    with pytest.raises(PermissionError, match="simulated storage permission failure"):
        asyncio.run(files.persist_upload(upload, tmp_path, {".pdb"}))

    monkeypatch.undo()
    assert existing.read_bytes() == b"existing content"


def test_upload_size_limit_removes_partial_file(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        files,
        "get_settings",
        lambda: SimpleNamespace(upload_limit_bytes=3, max_upload_mb=0),
    )
    upload = UploadFile(filename="large.pdb", file=BytesIO(b"too large"))
    with pytest.raises(HTTPException) as error:
        asyncio.run(files.persist_upload(upload, tmp_path, {".pdb"}))
    assert error.value.status_code == 413
    assert not (tmp_path / "large.pdb").exists()


def test_upload_supports_smaller_remaining_batch_limit(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        files,
        "get_settings",
        lambda: SimpleNamespace(upload_limit_bytes=100, max_upload_mb=1),
    )
    upload = UploadFile(filename="ligand.sdf", file=BytesIO(b"more than remaining"))

    with pytest.raises(HTTPException) as error:
        asyncio.run(files.persist_upload(upload, tmp_path, {".sdf"}, max_bytes=5))

    assert error.value.status_code == 413
    assert "Combined batch uploads" in error.value.detail
    assert list(tmp_path.iterdir()) == []


def test_managed_upload_rechecks_global_storage_capacity_and_removes_partial_file(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(files, "get_settings", lambda: SimpleNamespace(
        upload_limit_bytes=1024, max_upload_mb=1, storage_dir=tmp_path, database_url="sqlite:///:memory:",
    ))
    monkeypatch.setattr(storage_reservations, "require_storage_capacity", lambda *_args, **_kwargs: {
        "admitted": False, "reason": "storage_budget_exceeded",
    })
    upload = UploadFile(filename="record.pdb", file=BytesIO(b"bounded scientific input"))

    with pytest.raises(HTTPException) as error:
        asyncio.run(files.persist_upload(upload, tmp_path / "uploads", {".pdb"}))

    assert error.value.status_code == 507
    assert not list((tmp_path / "uploads").glob("*"))


def test_managed_output_is_atomic_and_rejects_paths_outside_storage(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "scientific-storage"
    monkeypatch.setattr(files, "get_settings", lambda: SimpleNamespace(storage_dir=root, database_url=""))
    monkeypatch.setattr(storage_reservations, "require_storage_capacity", lambda *_args, **_kwargs: {"admitted": True})
    destination = root / "users" / "7" / "protein.pdb"
    assert files.write_managed_bytes(destination, b"ATOM\n", owner_id=7, purpose="test-output") == destination
    assert destination.read_bytes() == b"ATOM\n"
    with pytest.raises(HTTPException) as error:
        files.write_managed_bytes(tmp_path / "outside.pdb", b"ATOM\n", owner_id=7)
    assert error.value.status_code == 403
    assert not (tmp_path / "outside.pdb").exists()


def test_managed_output_capacity_denial_publishes_no_file(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "scientific-storage"
    monkeypatch.setattr(files, "get_settings", lambda: SimpleNamespace(storage_dir=root, database_url=""))
    monkeypatch.setattr(storage_reservations, "require_storage_capacity", lambda *_args, **_kwargs: {"admitted": False})
    with pytest.raises(HTTPException) as error:
        files.write_managed_bytes(root / "report.json", b"{}")
    assert error.value.status_code == 507
    assert not list(root.rglob("*.json"))
