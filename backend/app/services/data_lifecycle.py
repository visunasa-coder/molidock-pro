"""Owned, bounded retrieval and retention for explicitly selected provider records."""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import SessionLocal
from app.models import ScientificDataArtifact, ScientificDataPolicy
from app.services.ncbi import fetch_protein_fasta
from app.services.provider_responses import read_limited_text_response
from app.services.storage_accounting import _active_write_reservations
from app.services.storage_reservations import managed_write_reservation
from app.routers.pubchem import PUBCHEM_BASE_URL, _get_provider_response

GIB = 1024**3
MAX_RECORD_BYTES = 25 * 1024**2
TEMPORARY_RETENTION_HOURS = 24
DEFAULT_CACHE_DAYS = 7
DEFAULT_ARCHIVE_QUOTA_BYTES = 10 * GIB
MODE_LIMITS = {"temporary": 10 * GIB, "cached": 5 * GIB}
_PROVIDERS = {"pubchem", "rcsb_pdb", "ncbi_protein", "ncbi_gene", "clinvar", "uniprot"}


def get_policy(db: Session, user_id: int) -> dict:
    row = db.get(ScientificDataPolicy, user_id)
    stored_mode = row.retention_mode if row else "temporary"
    return {
        "retention_mode": stored_mode if stored_mode in {"temporary", "archive"} else "temporary",
        "cache_retention_days": row.cache_retention_days if row else DEFAULT_CACHE_DAYS,
        "archive_quota_bytes": row.archive_quota_bytes if row else DEFAULT_ARCHIVE_QUOTA_BYTES,
    }


def set_policy(db: Session, user_id: int, mode: str, *, cache_days: int = DEFAULT_CACHE_DAYS) -> dict:
    if mode not in {"temporary", "archive"}:
        raise ValueError("Scientific provider records may be retained temporarily or explicitly archived; persistent caching is disabled.")
    if isinstance(cache_days, bool) or not 1 <= cache_days <= 365:
        raise ValueError("Cache expiration must be between 1 and 365 days.")
    row = db.get(ScientificDataPolicy, user_id)
    if row is None:
        row = ScientificDataPolicy(user_id=user_id, retention_mode=mode, cache_retention_days=cache_days,
                                   archive_quota_bytes=DEFAULT_ARCHIVE_QUOTA_BYTES)
        db.add(row)
    else:
        row.retention_mode = mode
        row.cache_retention_days = cache_days
        row.updated_at = datetime.now(timezone.utc)
    db.commit()
    return get_policy(db, user_id)


def _retrieve(provider: str, record_id: str) -> tuple[str, str, str, bytes]:
    if provider not in _PROVIDERS:
        raise ValueError("Provider must be pubchem, rcsb_pdb, ncbi_protein, ncbi_gene, clinvar, or uniprot.")
    if provider == "pubchem":
        if not re.fullmatch(r"[0-9]{1,20}", record_id):
            raise ValueError("PubChem record identifier must be a positive CID.")
        cid = int(record_id)
        if cid <= 0:
            raise ValueError("PubChem record identifier must be a positive CID.")
        url = f"{PUBCHEM_BASE_URL}/cid/{cid}/SDF?record_type=3d"
        response = _get_provider_response(url, timeout=30, not_found_detail="3D SDF not available for this PubChem CID", stream=True)
        text = read_limited_text_response(response, max_bytes=MAX_RECORD_BYTES, provider="PubChem")
        if "$$$$" not in text.splitlines():
            raise HTTPException(status_code=502, detail="PubChem returned an invalid SDF record.")
        return "PubChem", str(cid), f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}", text.encode("utf-8")
    if provider == "rcsb_pdb":
        pdb_id = record_id.upper()
        if not re.fullmatch(r"[0-9][A-Z0-9]{3}", pdb_id):
            raise ValueError("RCSB record identifier must be a four-character PDB ID.")
        url = f"https://files.rcsb.org/download/{pdb_id}.pdb"
        try:
            response = requests.get(url, timeout=30, stream=True)
            if response.status_code == 404:
                response.close()
                raise HTTPException(status_code=404, detail="RCSB PDB record not found.")
            response.raise_for_status()
        except requests.RequestException:
            raise HTTPException(status_code=502, detail="RCSB PDB retrieval failed.") from None
        text = read_limited_text_response(response, max_bytes=MAX_RECORD_BYTES, provider="RCSB PDB")
        if not any(line.startswith(("ATOM  ", "HETATM")) for line in text.splitlines()):
            raise HTTPException(status_code=502, detail="RCSB returned a PDB file without atom records.")
        return "RCSB PDB", pdb_id, f"https://www.rcsb.org/structure/{pdb_id}", text.encode("utf-8")
    if provider == "uniprot":
        accession = record_id.upper()
        if not re.fullmatch(r"[A-Z0-9-]{6,13}", accession):
            raise ValueError("UniProt accession is invalid.")
        url = f"https://rest.uniprot.org/uniprotkb/{accession}.fasta"
        try:
            response = requests.get(url, headers={"User-Agent": "MoliDockPro/1.0 (selective scientific record retrieval)"}, timeout=(3, 10), stream=True)
            if response.status_code == 404:
                response.close()
                raise HTTPException(status_code=404, detail="UniProt record not found.")
            response.raise_for_status()
        except requests.RequestException:
            raise HTTPException(status_code=502, detail="UniProt record retrieval failed.") from None
        fasta = read_limited_text_response(response, max_bytes=MAX_RECORD_BYTES, provider="UniProt")
        lines = [line.strip() for line in fasta.splitlines() if line.strip()]
        if len(lines) < 2 or not lines[0].startswith(">") or any(not re.fullmatch(r"[A-Za-z*.-]+", line) for line in lines[1:]):
            raise HTTPException(status_code=502, detail="UniProt returned an invalid FASTA record.")
        return "UniProtKB", accession, f"https://www.uniprot.org/uniprotkb/{accession}", fasta.encode("utf-8")
    if provider in {"ncbi_gene", "clinvar"}:
        provider_label = "NCBI Gene" if provider == "ncbi_gene" else "NCBI ClinVar"
        database = "gene" if provider == "ncbi_gene" else "clinvar"
        source_url = f"https://www.ncbi.nlm.nih.gov/gene/{record_id}" if provider == "ncbi_gene" else f"https://www.ncbi.nlm.nih.gov/clinvar/variation/{record_id}/"
        if not re.fullmatch(r"[1-9][0-9]{0,11}", record_id):
            raise ValueError(f"{provider_label} record identifier must be a positive numeric ID.")
        from app.config import get_settings

        settings = get_settings()
        params = {"db": database, "id": record_id, "retmode": "json", "tool": settings.ncbi_tool}
        if settings.ncbi_email:
            params["email"] = settings.ncbi_email
        if settings.ncbi_api_key:
            params["api_key"] = settings.ncbi_api_key
        url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
        try:
            response = requests.get(url, params=params, headers={"User-Agent": "MoliDockPro/1.0 (selective scientific record retrieval)"}, timeout=(3, 10), stream=True)
            response.raise_for_status()
            payload = read_limited_text_response(response, max_bytes=MAX_RECORD_BYTES, provider=provider_label)
            data = json.loads(payload)
        except requests.RequestException:
            raise HTTPException(status_code=502, detail="NCBI Gene record retrieval failed.") from None
        except (HTTPException, json.JSONDecodeError, UnicodeError):
            raise HTTPException(status_code=502, detail="NCBI Gene returned an invalid or oversized summary.") from None
        summary = (data.get("result") or {}).get(record_id)
        if not isinstance(summary, dict) or str(summary.get("uid")) != record_id:
            raise HTTPException(status_code=404, detail=f"{provider_label} record not found.")
        content = json.dumps({"provider": provider_label, "source_identifier": record_id, "retrieved_at": datetime.now(timezone.utc).isoformat(), "summary": summary}, ensure_ascii=False, indent=2).encode("utf-8")
        return provider_label, record_id, source_url, content
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", record_id):
        raise ValueError("NCBI protein accession is invalid.")
    fasta = fetch_protein_fasta(record_id)
    return "NCBI Protein", fasta["accession"], fasta["providerUrl"], fasta["fasta"].encode("utf-8")


def _managed_usage(root: Path) -> tuple[int, dict[str, int], dict[int, int]]:
    total = 0
    by_mode = {"temporary": 0, "cached": 0, "archive": 0}
    by_owner: dict[int, int] = {}
    if not root.exists():
        return total, by_mode, by_owner
    for artifact_file in root.rglob("*"):
        if artifact_file.is_symlink() or not artifact_file.is_file():
            continue
        try:
            size = artifact_file.stat().st_size
            relative = artifact_file.relative_to(root)
            owner_id = int(relative.parts[0])
            mode = relative.parts[1]
        except (OSError, ValueError, IndexError):
            continue
        total += size
        if mode in by_mode:
            by_mode[mode] += size
            by_owner[owner_id] = by_owner.get(owner_id, 0) + size if mode == "archive" else by_owner.get(owner_id, 0)
    return total, by_mode, by_owner


def _managed_path(settings: Settings, relative_path: str) -> Path:
    root_path = settings.storage_dir / "scientific-data"
    if root_path.is_symlink():
        raise HTTPException(status_code=403, detail="Scientific data storage path is not safe.")
    root = root_path.resolve()
    relative = Path(relative_path)
    if relative.is_absolute() or any(part in {"..", ""} for part in relative.parts):
        raise HTTPException(status_code=403, detail="Scientific data artifact path is invalid.")
    candidate = root / relative
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise HTTPException(status_code=403, detail="Scientific data artifact path is not safe.")
    resolved = candidate.resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        raise HTTPException(status_code=403, detail="Scientific data artifact path is outside managed storage.") from None
    return resolved


def _metadata(row: ScientificDataArtifact) -> dict:
    return {
        "id": row.id, "provider": row.provider, "source_identifier": row.source_identifier,
        "source_url": row.source_url, "file_name": row.file_name, "sha256": row.sha256,
        "size_bytes": row.size_bytes, "retention_mode": row.retention_mode,
        "created_at": row.created_at.isoformat(), "expires_at": row.expires_at.isoformat() if row.expires_at else None,
    }


def retrieve_selected_record(db: Session, user_id: int, provider: str, record_id: str, settings: Settings | None = None) -> dict:
    settings = settings or get_settings()
    policy = get_policy(db, user_id)
    # Older policy rows may still say "cached". Treat them as temporary so
    # upgrades neither consult nor create a persistent provider-response cache.
    mode = "archive" if policy["retention_mode"] == "archive" else "temporary"
    provider_name, source_id, source_url, content = _retrieve(provider, record_id)
    size = len(content)
    if size > MAX_RECORD_BYTES:
        raise HTTPException(status_code=413, detail="Selected provider record exceeds the 25 MiB retrieval limit.")
    db.rollback()  # release read-only policy/cache locks before the cross-worker admission transaction
    with managed_write_reservation(
        settings.storage_dir, size, database_url=getattr(settings, "database_url", None),
        owner_id=user_id, retention_mode=mode, purpose="selected-scientific-record",
        operation="bounded_online_retrieval",
    ):
        root = (settings.storage_dir / "scientific-data").resolve()
        _, by_mode, by_owner = _managed_usage(root)
        active_mode_reservations = _active_write_reservations(
            getattr(settings, "database_url", None), retention_mode=mode,
        )
        if mode in MODE_LIMITS and by_mode[mode] + active_mode_reservations > MODE_LIMITS[mode]:
            raise HTTPException(status_code=507, detail=f"The {mode} storage quota is full; change retention mode or clean eligible data.")
        if mode == "archive":
            owner_reservations = _active_write_reservations(
                getattr(settings, "database_url", None), owner_id=user_id, retention_mode="archive",
            )
            if by_owner.get(user_id, 0) + owner_reservations > policy["archive_quota_bytes"]:
                raise HTTPException(status_code=507, detail="Your research archive quota is full.")

        artifact_id = str(uuid.uuid4())
        extension = {"pubchem": "sdf", "rcsb_pdb": "pdb", "ncbi_protein": "fasta", "ncbi_gene": "json", "clinvar": "json", "uniprot": "fasta"}[provider]
        relative = Path(str(user_id)) / mode / f"{artifact_id}.{extension}"
        destination = _managed_path(settings, str(relative))
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(destination.suffix + ".part")
        now = datetime.now(timezone.utc)
        expires = now + timedelta(hours=TEMPORARY_RETENTION_HOURS) if mode == "temporary" else None
        try:
            with temporary.open("xb") as output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, destination)
            row = ScientificDataArtifact(
                id=artifact_id, user_id=user_id, provider=provider_name, source_identifier=source_id,
                source_url=source_url, relative_path=str(relative), file_name=destination.name,
                sha256=hashlib.sha256(content).hexdigest(), size_bytes=size, retention_mode=mode,
                created_at=now, expires_at=expires,
            )
            db.add(row)
            db.commit()
        except Exception:
            db.rollback()
            try:
                temporary.unlink(missing_ok=True)
                destination.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return _metadata(row)


def list_artifacts(db: Session, user_id: int) -> list[dict]:
    rows = db.scalars(select(ScientificDataArtifact).where(
        ScientificDataArtifact.user_id == user_id, ScientificDataArtifact.deleted_at.is_(None)
    ).order_by(ScientificDataArtifact.created_at.desc()).limit(500)).all()
    return [_metadata(row) for row in rows]


def artifact_path(db: Session, user_id: int, artifact_id: str, settings: Settings | None = None) -> tuple[Path, ScientificDataArtifact]:
    row = db.scalar(select(ScientificDataArtifact).where(
        ScientificDataArtifact.id == artifact_id, ScientificDataArtifact.user_id == user_id,
        ScientificDataArtifact.deleted_at.is_(None),
    ))
    if row is None:
        raise HTTPException(status_code=404, detail="Scientific data artifact not found.")
    settings = settings or get_settings()
    path = _managed_path(settings, row.relative_path)
    if not path.is_file():
        raise HTTPException(status_code=410, detail="Scientific data artifact file is no longer available.")
    return path, row


def cleanup_expired(db: Session, *, user_id: int | None = None, now: datetime | None = None, settings: Settings | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    settings = settings or get_settings()
    query = select(ScientificDataArtifact).where(
        ScientificDataArtifact.deleted_at.is_(None),
        ScientificDataArtifact.expires_at.is_not(None),
        ScientificDataArtifact.expires_at <= now,
        ScientificDataArtifact.retention_mode.in_(["temporary", "cached"]),
        ScientificDataArtifact.active_job_id.is_(None),
    )
    if user_id is not None:
        query = query.where(ScientificDataArtifact.user_id == user_id)
    rows = db.scalars(query).all()
    removed = 0
    for row in rows:
        path = _managed_path(settings, row.relative_path)
        try:
            path.unlink(missing_ok=True)
            row.deleted_at = now
            removed += 1
        except OSError:
            continue
    db.commit()
    return {"removed_artifacts": removed, "archive_files_deleted": 0}


def cleanup_expired_scientific_data_once() -> dict:
    db = SessionLocal()
    try:
        return cleanup_expired(db)
    finally:
        db.close()
