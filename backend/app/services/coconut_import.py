"""Bounded, restartable importer for the official COCONUT CSV-lite release."""
from __future__ import annotations

import csv
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models import PhytochemicalRecord

RELEASE = "2026-11"
LICENSE = "CC0-1.0"
SOURCE_URL = "https://coconut.naturalproducts.net/download"
MAX_ARCHIVE_BYTES = 250 * 1024 * 1024


def _validate_smiles(smiles: str) -> str:
    """Return a parse status without making RDKit a required import dependency."""
    try:
        from rdkit import Chem
    except Exception:
        return "unverified"
    try:
        return "valid" if Chem.MolFromSmiles(smiles) is not None else "invalid"
    except Exception:
        return "unverified"


def apply_coconut_validation_report(db: Session, report: dict) -> dict:
    """Apply a complete, release-matched audit to existing source rows.

    This does not reparse or rewrite source structures. A report must account for
    the entire imported release and identify every invalid source record.
    """
    invalid_ids = report.get("invalid_record_examples")
    invalid_count = report.get("invalid_smiles")
    record_count = report.get("records_seen")
    release = report.get("archive_release")
    if (
        release != RELEASE
        or not isinstance(record_count, int)
        or record_count < 1
        or not isinstance(invalid_count, int)
        or invalid_count < 0
        or not isinstance(invalid_ids, list)
        or len(invalid_ids) != invalid_count
        or any(not isinstance(item, str) or not item for item in invalid_ids)
        or len(set(invalid_ids)) != len(invalid_ids)
    ):
        raise ValueError("Structure audit is incomplete, malformed, or for a different COCONUT release.")

    release_filter = (PhytochemicalRecord.provider == "COCONUT", PhytochemicalRecord.provider_version == release)
    imported_count = db.scalar(select(func.count()).select_from(PhytochemicalRecord).where(*release_filter))
    if imported_count != record_count:
        raise ValueError("Structure audit record count does not match the imported COCONUT release.")
    if invalid_ids:
        found = set(db.scalars(select(PhytochemicalRecord.provider_record_id).where(
            *release_filter, PhytochemicalRecord.provider_record_id.in_(invalid_ids)
        )).all())
        if found != set(invalid_ids):
            raise ValueError("Structure audit invalid identifiers do not match imported source records.")

    db.execute(update(PhytochemicalRecord).where(*release_filter).values(structure_validation_status="valid"))
    if invalid_ids:
        db.execute(update(PhytochemicalRecord).where(
            *release_filter, PhytochemicalRecord.provider_record_id.in_(invalid_ids)
        ).values(structure_validation_status="invalid"))
    return {"records_validated": record_count - invalid_count, "records_invalid": invalid_count,
            "invalid_provider_record_ids": invalid_ids, "release": release}


def _field(row: dict[str, str], *names: str) -> str:
    values = {str(key).strip().casefold().replace(" ", "_"): value for key, value in row.items() if key}
    for name in names:
        value = values.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def import_coconut_csv_lite(
    db: Session,
    archive_path: str | Path,
    checkpoint_path: str | Path,
    *,
    max_records: int = 100,
    batch_size: int = 100,
) -> dict:
    """Import at most `max_records` source rows; checkpoint after each committed batch.

    Resume is bound to the exact archive digest and CSV member. Records are source
    preserving and keyed by COCONUT identifier; no stereoisomer collapsing occurs.
    """
    archive = Path(archive_path).resolve(strict=True)
    checkpoint = Path(checkpoint_path).resolve()
    if not archive.is_file() or archive.stat().st_size > MAX_ARCHIVE_BYTES:
        raise ValueError("COCONUT archive must be a regular file no larger than 250 MiB.")
    if not 1 <= max_records <= 100_000 or not 1 <= batch_size <= 500:
        raise ValueError("Import bounds are max_records 1..100000 and batch_size 1..500.")
    digest = hashlib.sha256()
    with archive.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    archive_hash = digest.hexdigest()
    state = {"archive_sha256": archive_hash, "release": RELEASE, "member": "", "row_cursor": 0, "inserted": 0, "updated": 0, "quarantined": 0}
    if checkpoint.exists():
        saved = json.loads(checkpoint.read_text(encoding="utf-8"))
        if saved.get("archive_sha256") != archive_hash or saved.get("release") != RELEASE:
            raise ValueError("Checkpoint belongs to a different archive or release.")
        state.update(saved)

    with ZipFile(archive) as zipped:
        candidates = [name for name in zipped.namelist() if name.casefold().endswith(".csv") and "lite" not in Path(name).name.casefold().replace("coconut_csv_lite", "")]
        # Prefer the single principal compounds CSV; reject ambiguous archives.
        if not candidates:
            candidates = [name for name in zipped.namelist() if name.casefold().endswith(".csv")]
        member = state.get("member") or (candidates[0] if len(candidates) == 1 else "")
        if not member or member not in candidates:
            raise ValueError("Archive did not contain one unambiguous CSV member.")
        state["member"] = member
        imported_this_call = 0
        with zipped.open(member) as binary, __import__("io").TextIOWrapper(binary, encoding="utf-8-sig", newline="") as text:
            reader = csv.DictReader(text)
            if not reader.fieldnames or not any(name.casefold() in {"identifier", "coconut_id", "id"} for name in reader.fieldnames):
                raise ValueError("COCONUT CSV is missing a recognized source identifier column.")
            batch_count = 0
            for row_number, row in enumerate(reader, start=1):
                if row_number <= int(state["row_cursor"]):
                    continue
                if imported_this_call >= max_records:
                    break
                record_id = _field(row, "identifier", "coconut_id", "id")
                smiles = _field(row, "canonical_smiles", "smiles", "sugar_free_smiles")
                name = _field(row, "name", "iupac_name", "identifier")
                if not record_id or not smiles or not name:
                    state["quarantined"] += 1
                else:
                    molecular_weight = _field(row, "molecular_weight", "exact_molecular_weight")
                    try:
                        weight = float(molecular_weight) if molecular_weight else None
                        if weight is not None and (weight <= 0 or weight > 100000):
                            weight = None
                    except ValueError:
                        weight = None
                    values = {
                        "name": name[:300], "canonical_smiles": smiles[:10000],
                        "structure_validation_status": _validate_smiles(smiles),
                        "inchikey": _field(row, "standard_inchi_key", "inchikey")[:32],
                        "molecular_formula": _field(row, "molecular_formula", "formula")[:120],
                        "molecular_weight": weight, "provider": "COCONUT", "provider_record_id": record_id[:200],
                        "provider_version": RELEASE, "license_id": LICENSE,
                        "commercial_use": True, "redistribution_allowed": True,
                        "attribution": "COCONUT curated dataset, November 2026 (CC0-1.0)",
                        "provenance_json": {"source_url": SOURCE_URL, "dataset_release": RELEASE, "archive_sha256": archive_hash,
                                            "source_row": row_number, "structure_isomerism": "preserved as supplied by source"},
                        "updated_at": datetime.now(timezone.utc),
                    }
                    existing = db.execute(select(PhytochemicalRecord).where(
                        PhytochemicalRecord.provider == "COCONUT", PhytochemicalRecord.provider_record_id == record_id[:200]
                    )).scalar_one_or_none()
                    if existing:
                        for key, value in values.items():
                            setattr(existing, key, value)
                        state["updated"] += 1
                    else:
                        db.add(PhytochemicalRecord(**values))
                        state["inserted"] += 1
                state["row_cursor"] = row_number
                imported_this_call += 1
                batch_count += 1
                if batch_count >= batch_size:
                    db.commit()
                    _write_checkpoint(checkpoint, state)
                    batch_count = 0
            if batch_count:
                db.commit()
                _write_checkpoint(checkpoint, state)
    state["finished"] = imported_this_call < max_records
    state["source_url"] = SOURCE_URL
    _write_checkpoint(checkpoint, state)
    return {**state, "processed_this_call": imported_this_call, "archive_bytes": archive.stat().st_size}


def _write_checkpoint(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
    os.replace(temporary, path)
