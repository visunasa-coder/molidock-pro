import hashlib
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, UploadFile, status

from app.config import get_settings
from app.services.storage_reservations import managed_write_reservation


SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
ALLOWED_PROTEIN_EXTENSIONS = {".pdb", ".pdbqt"}
ALLOWED_LIGAND_EXTENSIONS = {".sdf", ".mol", ".mol2", ".pdb", ".pdbqt", ".smi", ".smiles"}
STORAGE_RECHECK_INTERVAL_BYTES = 4 * 1024 * 1024
UPLOAD_READ_CHUNK_BYTES = STORAGE_RECHECK_INTERVAL_BYTES


@dataclass(frozen=True)
class StoredFile:
    original_name: str
    path: Path
    sha256: str
    size_bytes: int


def write_managed_bytes(path: Path, content: bytes, *, owner_id: int | None = None, purpose: str = "scientific-output", settings=None) -> Path:
    """Atomically publish bytes below the configured storage root under admission."""
    if not isinstance(content, bytes):
        raise TypeError("Managed scientific output must be serialized to bytes.")
    settings = settings or get_settings()
    root = Path(settings.storage_dir).resolve()
    destination = Path(path).resolve()
    try:
        destination.relative_to(root)
    except ValueError:
        raise HTTPException(status_code=403, detail="Scientific output path resolves outside managed storage.") from None
    if destination == root:
        raise HTTPException(status_code=403, detail="Scientific output path must name a file below managed storage.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.part")
    try:
        with managed_write_reservation(
            root, max(1, len(content)), database_url=getattr(settings, "database_url", None),
            owner_id=owner_id, purpose=purpose,
        ):
            with temporary.open("xb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return destination


def write_managed_text(path: Path, content: str, *, owner_id: int | None = None, purpose: str = "scientific-output", settings=None) -> Path:
    return write_managed_bytes(path, content.encode("utf-8"), owner_id=owner_id, purpose=purpose, settings=settings)


def safe_filename(name: str, fallback: str = "upload.dat") -> str:
    clean = SAFE_NAME_RE.sub("_", Path(name or fallback).name).strip("._")
    return clean or fallback


async def persist_upload(
    upload: UploadFile,
    destination_dir: Path,
    allowed_extensions: set[str],
    *,
    max_bytes: int | None = None,
) -> StoredFile:
    settings = get_settings()
    destination_dir.mkdir(parents=True, exist_ok=True)
    filename = safe_filename(upload.filename or "upload.dat")
    suffix = Path(filename).suffix.lower()
    if suffix not in allowed_extensions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type {suffix}. Allowed: {', '.join(sorted(allowed_extensions))}",
        )

    output_path = destination_dir / filename
    hasher = hashlib.sha256()
    size = 0
    limit_bytes = settings.upload_limit_bytes if max_bytes is None else min(settings.upload_limit_bytes, max_bytes)
    created_output = False
    configured_storage = getattr(settings, "storage_dir", None)
    storage_root = configured_storage.resolve() if configured_storage is not None else None
    try:
        if storage_root is None:
            raise ValueError
        destination_dir.absolute().relative_to(storage_root)
    except ValueError:
        storage_managed = False
    else:
        try:
            destination_dir.resolve().relative_to(storage_root)
        except ValueError:
            raise HTTPException(status_code=403, detail="Upload destination resolves outside managed storage.") from None
        storage_managed = True

    try:
        while True:
            try:
                handle = output_path.open("xb")
                created_output = True
                break
            except FileExistsError:
                suffix = Path(filename).suffix
                stem = filename[:-len(suffix)] if suffix else filename
                output_path = destination_dir / f"{stem}-{uuid.uuid4().hex[:8]}{suffix}"

        with handle:
            while chunk := await upload.read(UPLOAD_READ_CHUNK_BYTES):
                size += len(chunk)
                if size > limit_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=(
                            f"Upload exceeds {settings.max_upload_mb} MB limit"
                            if limit_bytes == settings.upload_limit_bytes
                            else "Combined batch uploads exceed the configured upload limit"
                        ),
                    )
                hasher.update(chunk)
                if storage_managed:
                    with managed_write_reservation(
                        storage_root, len(chunk), database_url=getattr(settings, "database_url", None),
                        purpose="streamed-scientific-upload",
                    ):
                        handle.write(chunk)
                else:
                    handle.write(chunk)
    except Exception:
        # The file handle must be closed before cleanup, especially on Windows.
        if created_output:
            output_path.unlink(missing_ok=True)
        raise

    if size == 0:
        output_path.unlink(missing_ok=True)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty")

    return StoredFile(original_name=filename, path=output_path, sha256=hasher.hexdigest(), size_bytes=size)


def assert_inside_storage(path: Path) -> Path:
    settings = get_settings()
    resolved = path.resolve()
    storage = settings.storage_dir.resolve()
    if storage not in resolved.parents and resolved != storage:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="File is outside managed storage")
    return resolved

