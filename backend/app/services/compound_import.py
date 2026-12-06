"""Bounded CSV compound-library ingestion with explicit per-row outcomes."""

import csv
from io import StringIO

from fastapi import HTTPException

from app.services.chemistry import calculate_chemistry_descriptors


MAX_COMPOUND_IMPORT_BYTES = 2 * 1024 * 1024
MAX_COMPOUND_IMPORT_ROWS = 500
REQUIRED_COLUMNS = {"name", "smiles"}
OPTIONAL_COLUMNS = {"source", "source_identifier"}


def parse_compound_library_csv(content: bytes) -> tuple[list[dict], list[dict]]:
    """Return chemically parsed candidates and row-scoped validation failures.

    Canonical duplicates are intentionally left in the candidates list so the
    database-aware layer can report whether each duplicate was already saved
    or appeared earlier in this import.
    """
    if not content:
        raise HTTPException(status_code=400, detail="CSV file is empty.")
    if len(content) > MAX_COMPOUND_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="Compound CSV exceeds the 2 MiB import limit.")
    try:
        text = content.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="Compound CSV must be UTF-8 encoded.") from exc

    try:
        reader = csv.DictReader(StringIO(text, newline=""), strict=True)
        if not reader.fieldnames:
            raise HTTPException(status_code=400, detail="CSV must include name and smiles columns.")
        fieldnames = [value.strip().casefold() if value else "" for value in reader.fieldnames]
        if len(fieldnames) != len(set(fieldnames)):
            raise HTTPException(status_code=400, detail="CSV contains duplicate column names.")
        if not REQUIRED_COLUMNS.issubset(fieldnames):
            raise HTTPException(status_code=400, detail="CSV must include name and smiles columns.")
        if set(fieldnames) - REQUIRED_COLUMNS - OPTIONAL_COLUMNS:
            raise HTTPException(status_code=400, detail="CSV contains unsupported columns; use name, smiles, source, and source_identifier.")
        reader.fieldnames = fieldnames
        candidates: list[dict] = []
        failures: list[dict] = []
        for row_number, row in enumerate(reader, start=2):
            if row_number > MAX_COMPOUND_IMPORT_ROWS + 1:
                raise HTTPException(status_code=413, detail=f"Compound CSV exceeds {MAX_COMPOUND_IMPORT_ROWS} data rows.")
            name = (row.get("name") or "").strip()
            smiles = (row.get("smiles") or "").strip()
            if None in row:
                failures.append({"row": row_number, "name": name[:200], "reason": "Row contains more values than the declared CSV columns."})
                continue
            if not name or len(name) > 200:
                failures.append({"row": row_number, "name": name[:200], "reason": "Name is required and must be at most 200 characters."})
                continue
            if any(ord(char) < 32 and char not in "\t" for char in name):
                failures.append({"row": row_number, "name": name[:200], "reason": "Name contains unsupported control characters."})
                continue
            if not smiles:
                failures.append({"row": row_number, "name": name, "reason": "SMILES is required."})
                continue
            source = (row.get("source") or "csv_import").strip() or "csv_import"
            identifier = (row.get("source_identifier") or "").strip()
            if len(source) > 100 or len(identifier) > 120:
                failures.append({"row": row_number, "name": name, "reason": "Source or source identifier exceeds its length limit."})
                continue
            if any(ord(char) < 32 and char not in "\t" for char in source + identifier):
                failures.append({"row": row_number, "name": name, "reason": "Source metadata contains unsupported control characters."})
                continue
            try:
                descriptors = calculate_chemistry_descriptors(smiles)
            except HTTPException as exc:
                if exc.status_code == 503:
                    raise
                failures.append({"row": row_number, "name": name, "reason": str(exc.detail)[:240]})
                continue
            candidates.append({
                "row": row_number,
                "name": name,
                "input_smiles": smiles,
                "canonical_smiles": descriptors["canonical_smiles"],
                "source": source,
                "source_identifier": identifier,
                "descriptor_json": descriptors,
            })
        return candidates, failures
    except csv.Error as exc:
        raise HTTPException(status_code=400, detail="CSV syntax is invalid.") from exc
