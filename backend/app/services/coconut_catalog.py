"""Bounded read-only access to an explicitly configured COCONUT SQLite catalog."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any


REQUIRED_COLUMNS = {
    "phytochemical_records": {
        "id", "name", "canonical_smiles", "inchikey", "molecular_formula",
        "molecular_weight", "provider", "provider_record_id", "provider_version",
        "license_id", "commercial_use", "redistribution_allowed", "attribution",
        "provenance_json",
    },
    "phytochemical_occurrences": {"id", "record_id"},
}
RECORD_FIELDS = (
    "id", "name", "canonical_smiles", "inchikey", "molecular_formula",
    "molecular_weight", "provider", "provider_record_id", "provider_version",
    "license_id", "commercial_use", "redistribution_allowed", "attribution",
    "provenance_json",
)
MAX_SOURCE_PROVENANCE_BYTES = 16 * 1024


class CatalogUnavailable(RuntimeError):
    """Raised when the selected catalog is absent, inaccessible, or incompatible."""


def _connect(path: Path) -> sqlite3.Connection:
    try:
        resolved = path.expanduser().resolve(strict=True)
        if not resolved.is_file() or resolved.suffix.lower() not in {".sqlite", ".sqlite3", ".db"}:
            raise CatalogUnavailable("Configured catalog must be an existing SQLite database file.")
        connection = sqlite3.connect(resolved.as_uri() + "?mode=ro", uri=True, timeout=2)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not REQUIRED_COLUMNS.keys() <= tables:
            connection.close()
            raise CatalogUnavailable("Configured catalog does not contain the required natural-product tables.")
        for table, expected in REQUIRED_COLUMNS.items():
            actual = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
            if not expected <= actual:
                connection.close()
                raise CatalogUnavailable("Configured catalog schema is incompatible with the read-only adapter.")
        return connection
    except CatalogUnavailable:
        raise
    except (OSError, sqlite3.Error, ValueError) as exc:
        raise CatalogUnavailable("Configured catalog could not be opened safely as read-only SQLite.") from exc


def _decode_provenance(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def catalog_status(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {"available": False, "configured": False, "reason": "No local catalog path is configured."}
    connection = _connect(path)
    try:
        count = connection.execute("SELECT COUNT(*) FROM phytochemical_records").fetchone()[0]
        occurrences = connection.execute("SELECT COUNT(*) FROM phytochemical_occurrences").fetchone()[0]
        releases = [dict(row) for row in connection.execute(
            "SELECT provider, provider_version, license_id, COUNT(*) AS records "
            "FROM phytochemical_records GROUP BY provider, provider_version, license_id ORDER BY provider, provider_version"
        )]
        return {
            "available": True,
            "configured": True,
            "access": "read-only SQLite; records remain in the selected source database",
            "record_count": count,
            "occurrence_count": occurrences,
            "source_releases": releases,
            "scientific_validation": "not revalidated by this adapter; source metadata is preserved as reported",
            "reuse_review": "license and commercial-use fields are source metadata, not independent legal clearance",
        }
    finally:
        connection.close()


def catalog_schema_available(path: Path | None) -> bool:
    """Perform a low-cost schema/runtime probe without scanning catalog rows."""
    if path is None:
        return False
    try:
        connection = _connect(path)
    except CatalogUnavailable:
        return False
    connection.close()
    return True


def search_catalog(
    path: Path,
    *,
    q: str = "",
    formula: str = "",
    molecular_weight_min: float | None = None,
    molecular_weight_max: float | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    connection = _connect(path)
    try:
        clauses: list[str] = []
        params: list[Any] = []
        term = q.strip()
        if term:
            escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            clauses.append("(name LIKE ? ESCAPE '\\' COLLATE NOCASE OR inchikey = ? COLLATE NOCASE OR provider_record_id = ? COLLATE NOCASE OR canonical_smiles = ?)")
            params.extend((f"{escaped}%", term, term, term))
        if formula.strip():
            clauses.append("molecular_formula = ? COLLATE NOCASE")
            params.append(formula.strip())
        if molecular_weight_min is not None:
            clauses.append("molecular_weight >= ?")
            params.append(molecular_weight_min)
        if molecular_weight_max is not None:
            clauses.append("molecular_weight <= ?")
            params.append(molecular_weight_max)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        total = connection.execute("SELECT COUNT(*) FROM phytochemical_records" + where, params).fetchone()[0]
        fields = ", ".join(RECORD_FIELDS)
        rows = connection.execute(
            f"SELECT {fields} FROM phytochemical_records{where} ORDER BY name COLLATE NOCASE, provider_record_id LIMIT ? OFFSET ?",
            [*params, limit + 1, offset],
        ).fetchall()
        has_more = len(rows) > limit
        items = []
        for row in rows[:limit]:
            item = dict(row)
            item["molecular_weight"] = float(item["molecular_weight"]) if item["molecular_weight"] is not None else None
            item["commercial_use"] = bool(item["commercial_use"])
            item["redistribution_allowed"] = bool(item["redistribution_allowed"])
            item["provenance"] = _decode_provenance(item.pop("provenance_json", None))
            item["occurrence_count"] = connection.execute(
                "SELECT COUNT(*) FROM phytochemical_occurrences WHERE record_id = ?", (item["id"],)
            ).fetchone()[0]
            items.append(item)
        return {
            "items": items,
            "limit": limit,
            "offset": offset,
            "returned": len(items),
            "total_matching": total,
            "has_more": has_more,
            "next_offset": offset + len(items) if has_more else None,
            "source": "configured_read_only_coconut_catalog",
            "identity_or_biological_activity_claim": "not established by catalog identity",
            "reuse_review": "license and commercial-use fields are source metadata, not independent legal clearance",
        }
    finally:
        connection.close()


def get_catalog_record(path: Path, record_id: str) -> dict[str, Any] | None:
    """Re-read one selected catalog record by exact source-local ID, read-only."""
    connection = _connect(path)
    try:
        fields = ", ".join(
            f"substr(provenance_json, 1, {MAX_SOURCE_PROVENANCE_BYTES + 1}) AS provenance_json, "
            f"length(provenance_json) AS provenance_source_length" if field == "provenance_json" else field
            for field in RECORD_FIELDS
        )
        row = connection.execute(
            f"SELECT {fields} FROM phytochemical_records WHERE id = ? LIMIT 1", (record_id,)
        ).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["molecular_weight"] = float(item["molecular_weight"]) if item["molecular_weight"] is not None else None
        item["commercial_use"] = bool(item["commercial_use"])
        item["redistribution_allowed"] = bool(item["redistribution_allowed"])
        source_length = item.pop("provenance_source_length", 0) or 0
        raw_provenance = item.pop("provenance_json", None)
        item["provenance_truncated"] = source_length > MAX_SOURCE_PROVENANCE_BYTES
        item["provenance"] = {} if item["provenance_truncated"] else _decode_provenance(raw_provenance)
        item["occurrence_count"] = connection.execute(
            "SELECT COUNT(*) FROM phytochemical_occurrences WHERE record_id = ?", (record_id,)
        ).fetchone()[0]
        return item
    finally:
        connection.close()


