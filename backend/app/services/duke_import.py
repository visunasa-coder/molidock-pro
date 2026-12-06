"""Bounded, restartable importer for USDA Dr. Duke's CC0 phytochemical data."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import PhytochemicalActivity, PhytochemicalOccurrence, PhytochemicalRecord

PROVIDER = "USDA_DUKE"
RELEASE = "2025-11-21"
LICENSE = "CC0-1.0"
DOI = "10.15482/USDA.ADC/1239279"
SOURCE_URL = "https://catalog.data.gov/dataset/dr-dukes-phytochemical-and-ethnobotanical-databases"
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
PHASES = ("chemicals", "occurrences", "activities")


def _rows(zipped: ZipFile, filename: str):
    with zipped.open(filename) as binary:
        yield from csv.DictReader(io.TextIOWrapper(binary, encoding="utf-8-sig", newline=""))


def _clean(row: dict, key: str) -> str:
    value = row.get(key, "")
    return value.strip() if isinstance(value, str) else ""


def import_duke_release(db: Session, archive_path: str | Path, checkpoint_path: str | Path,
                        *, max_rows: int = 200_000, batch_size: int = 500) -> dict:
    """Import source records without deriving structures or asserting efficacy.

    Each source row is keyed by its native ID (or stable row ordinal where the
    source omits an ID). A checkpoint is archive-bound and row-cursor-bound.
    Existing source IDs are upserted, making committed batches restart-safe.
    """
    archive = Path(archive_path).resolve(strict=True)
    checkpoint = Path(checkpoint_path).resolve()
    if not archive.is_file() or archive.stat().st_size > MAX_ARCHIVE_BYTES:
        raise ValueError("USDA Dr. Duke archive must be a regular file no larger than 32 MiB.")
    if not 1 <= max_rows <= 200_000 or not 1 <= batch_size <= 500:
        raise ValueError("Import bounds are max_rows 1..200000 and batch_size 1..500.")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    state = {"archive_sha256": digest, "release": RELEASE, "phase": PHASES[0], "row_cursor": 0,
             "rows_seen": {phase: 0 for phase in PHASES}, "complete": False}
    if checkpoint.exists():
        saved = json.loads(checkpoint.read_text(encoding="utf-8"))
        if saved.get("archive_sha256") != digest or saved.get("release") != RELEASE:
            raise ValueError("Checkpoint belongs to a different USDA Dr. Duke archive or release.")
        state.update(saved)
    if state.get("phase") not in PHASES or not isinstance(state.get("row_cursor"), int) or state["row_cursor"] < 0:
        raise ValueError("USDA Dr. Duke checkpoint phase or row cursor is invalid.")
    if state.get("complete") is True:
        return {"complete": True, "rows_this_call": 0, "rows_seen": state["rows_seen"], "checkpoint": str(checkpoint)}
    with ZipFile(archive) as zipped:
        infos = zipped.infolist()
        if sum(info.file_size for info in infos) > MAX_UNCOMPRESSED_BYTES or any(info.file_size > MAX_UNCOMPRESSED_BYTES for info in infos):
            raise ValueError("USDA Dr. Duke archive exceeds the 64 MiB uncompressed size limit.")
        required = {"CHEMICALS.csv", "FARMACY_NEW.csv", "AGGREGAC.csv", "FNFTAX.csv", "PARTS.csv", "REFERENCES.csv"}
        if not required.issubset(set(infos_by_name := {Path(info.filename).name for info in infos})):
            raise ValueError("USDA Dr. Duke archive is missing required source tables.")
        filenames = {Path(info.filename).name: info.filename for info in infos}
        taxa = {_clean(r, "FNFNUM"): r for r in _rows(zipped, filenames["FNFTAX.csv"])}
        parts = {_clean(r, "PPCO"): _clean(r, "PPNA") for r in _rows(zipped, filenames["PARTS.csv"])}
        references = {_clean(r, "REFERENCE"): _clean(r, "LONGREF") for r in _rows(zipped, filenames["REFERENCES.csv"])}
        chemical_by_name: dict[str, str] = {}
        for row in _rows(zipped, filenames["CHEMICALS.csv"]):
            key, name = _clean(row, "CHEMID"), _clean(row, "CHEM")
            if key and name:
                chemical_by_name.setdefault(name.casefold(), key)

        row_limit = max_rows
        rows_done = 0
        for phase_index, phase in enumerate(PHASES):
            if PHASES.index(phase) < PHASES.index(state["phase"]):
                continue
            filename = {"chemicals": "CHEMICALS.csv", "occurrences": "FARMACY_NEW.csv", "activities": "AGGREGAC.csv"}[phase]
            table = filenames[filename]
            skip = state["row_cursor"] if phase == state["phase"] else 0
            seen = 0
            pending = 0
            for row in _rows(zipped, table):
                seen += 1
                if seen <= skip:
                    continue
                if rows_done >= row_limit:
                    state.update(phase=phase, row_cursor=seen - 1, rows_seen={**state["rows_seen"], phase: seen - 1}, complete=False)
                    db.commit()
                    checkpoint.write_text(json.dumps(state, indent=2), encoding="utf-8")
                    return {"complete": False, "phase": phase, "rows_this_call": rows_done, "checkpoint": str(checkpoint)}
                rows_done += 1
                pending += 1
                state["rows_seen"][phase] = seen
                if phase == "chemicals":
                    source_id, name = _clean(row, "CHEMID"), _clean(row, "CHEM")
                    if not source_id or not name:
                        continue
                    chemical_by_name.setdefault(name.casefold(), source_id)
                    record_id = source_id
                    provenance = {"doi": DOI, "source_url": SOURCE_URL, "archive_sha256": digest,
                                  "source_table": filename, "source_name": name, "cas_number": _clean(row, "CASNUM")}
                    _upsert_record(db, record_id, name, provenance)
                elif phase == "occurrences":
                    source_id, chem = _clean(row, "CHEMID"), _clean(row, "CHEM")
                    chem_id = source_id or chemical_by_name.get(chem.casefold(), "")
                    chem_id = chem_id or f"UNRESOLVED-{_clean(row, 'FNFNUM')}-{_clean(row, 'PPCO')}-{seen}"
                    rec = _ensure_record(db, chem_id, chem or f"Unresolved Dr. Duke chemical {chem_id}", digest, filename)
                    fnf = _clean(row, "FNFNUM")
                    tax = taxa.get(fnf, {})
                    taxon = _clean(tax, "VALIDTAXNO") or _clean(tax, "TAXNO")
                    plant = _clean(tax, "TAXON")
                    occid = _clean(row, "FNFNUM") + ":" + str(seen)
                    existing = db.execute(select(PhytochemicalOccurrence).where(
                        PhytochemicalOccurrence.record_id == rec.id, PhytochemicalOccurrence.provider == PROVIDER,
                        PhytochemicalOccurrence.provider_occurrence_id == occid)).scalar_one_or_none()
                    values = dict(record_id=rec.id, provider=PROVIDER, provider_occurrence_id=occid,
                                  botanical_name=plant or "Unresolved taxon", taxon_id=taxon,
                                  plant_part=parts.get(_clean(row, "PPCO"), _clean(row, "PPCO")),
                                  geographic_context="", evidence_reference=references.get(_clean(row, "REFERENCE"), _clean(row, "REFERENCE")),
                                  provenance_json={"doi": DOI, "archive_sha256": digest, "source_table": filename,
                                                   "source_row": seen, "chemical_name_as_reported": chem,
                                                   "chemid_as_reported": source_id, "reference_code": _clean(row, "REFERENCE"),
                                                   "measurement": {k: _clean(row, k) for k in ("AMT_OR_LO", "AMT_HI", "AMT_ULHI", "QUANT_UNIT", "EOPCT_OR_LO", "EOPCT_HI") if _clean(row, k)}})
                    if existing is None:
                        db.add(PhytochemicalOccurrence(**values))
                else:
                    name = _clean(row, "CHEM")
                    chem_id = chemical_by_name.get(name.casefold(), "") or f"UNRESOLVED-NAME-{hashlib.sha256(name.casefold().encode()).hexdigest()[:24]}"
                    rec = _ensure_record(db, chem_id, name or f"Unresolved Dr. Duke chemical {chem_id}", digest, filename)
                    provider_id = _clean(row, "AGGNO") or str(seen)
                    reference = _clean(row, "REFERENCE")
                    existing = db.execute(select(PhytochemicalActivity).where(
                        PhytochemicalActivity.record_id == rec.id, PhytochemicalActivity.provider == PROVIDER,
                        PhytochemicalActivity.provider_activity_id == provider_id)).scalar_one_or_none()
                    values = dict(record_id=rec.id, provider=PROVIDER, provider_activity_id=provider_id,
                                  activity_name=_clean(row, "ACTIVITY") or "Unspecified source activity",
                                  dosage_or_observation=_clean(row, "DOSAGE"), evidence_reference=references.get(reference, reference),
                                  evidence_status="provider_reported", provenance_json={"doi": DOI, "archive_sha256": digest,
                                      "source_table": filename, "source_row": seen, "reference_code": reference,
                                      "reference_resolved": reference in references, "major_activity_flag": _clean(row, "MAJORACT")})
                    if existing is None:
                        db.add(PhytochemicalActivity(**values))
                if pending >= batch_size:
                    db.commit()
                    pending = 0
                    state.update(phase=phase, row_cursor=seen, rows_seen={**state["rows_seen"], phase: seen}, complete=False)
                    checkpoint.write_text(json.dumps(state, indent=2), encoding="utf-8")
            db.commit()
            next_phase = PHASES[phase_index + 1] if phase_index + 1 < len(PHASES) else phase
            next_cursor = 0 if next_phase != phase else seen
            state.update(phase=next_phase, row_cursor=next_cursor,
                         rows_seen={**state["rows_seen"], phase: seen}, complete=False)
            checkpoint.write_text(json.dumps(state, indent=2), encoding="utf-8")
        state.update(complete=True, phase=PHASES[-1], row_cursor=state["rows_seen"][PHASES[-1]])
        checkpoint.write_text(json.dumps(state, indent=2), encoding="utf-8")
        return {"complete": True, "rows_this_call": rows_done, "rows_seen": state["rows_seen"], "checkpoint": str(checkpoint)}


def _upsert_record(db: Session, source_id: str, name: str, provenance: dict) -> PhytochemicalRecord:
    record = db.execute(select(PhytochemicalRecord).where(
        PhytochemicalRecord.provider == PROVIDER, PhytochemicalRecord.provider_record_id == source_id
    )).scalar_one_or_none()
    if record is None:
        provenance = {**provenance, "source_names": [name]}
        values = _record_values(source_id, name, provenance)
        record = PhytochemicalRecord(**values)
        db.add(record)
        db.flush()
    else:
        merged = dict(record.provenance_json or {})
        aliases = list(merged.get("source_names", []))
        if name and name not in aliases:
            aliases.append(name)
        merged.update(provenance)
        merged["source_names"] = aliases
        record.provenance_json = merged
    return record


def _ensure_record(db: Session, source_id: str, name: str, digest: str, table: str) -> PhytochemicalRecord:
    record = db.execute(select(PhytochemicalRecord).where(
        PhytochemicalRecord.provider == PROVIDER, PhytochemicalRecord.provider_record_id == source_id
    )).scalar_one_or_none()
    if record is not None:
        return record
    provenance = {"doi": DOI, "source_url": SOURCE_URL, "archive_sha256": digest,
                  "source_table": table, "identity_resolution": "source_name_or_row_placeholder",
                  "structure_claim": "none; no structure was provided or inferred"}
    record = PhytochemicalRecord(**_record_values(source_id, name, provenance))
    db.add(record)
    db.flush()
    return record


def _record_values(source_id: str, name: str, provenance: dict) -> dict:
    return dict(name=name[:300], canonical_smiles="", structure_validation_status="unverified", inchikey="",
                molecular_formula="", molecular_weight=None, provider=PROVIDER, provider_record_id=source_id,
                provider_version=RELEASE, license_id=LICENSE, commercial_use=True, redistribution_allowed=True,
                attribution=f"USDA Dr. Duke's Phytochemical and Ethnobotanical Databases, {DOI}; CC0-1.0",
                provenance_json=provenance)
