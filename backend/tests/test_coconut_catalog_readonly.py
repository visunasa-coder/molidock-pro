import sqlite3

import pytest
from fastapi import HTTPException
from types import SimpleNamespace

from app.routers import phytochemicals
from app.services.coconut_catalog import CatalogUnavailable, catalog_schema_available, catalog_status, get_catalog_record, search_catalog


@pytest.fixture
def coconut_source(tmp_path):
    path = tmp_path / "source.sqlite"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE phytochemical_records (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, canonical_smiles TEXT NOT NULL,
            inchikey TEXT NOT NULL, molecular_formula TEXT NOT NULL, molecular_weight REAL,
            provider TEXT NOT NULL, provider_record_id TEXT NOT NULL, provider_version TEXT NOT NULL,
            license_id TEXT NOT NULL, commercial_use INTEGER NOT NULL,
            redistribution_allowed INTEGER NOT NULL, attribution TEXT NOT NULL, provenance_json TEXT NOT NULL
        );
        CREATE TABLE phytochemical_occurrences (id TEXT PRIMARY KEY, record_id TEXT NOT NULL);
        INSERT INTO phytochemical_records VALUES
          ('a', 'Caffeine', 'Cn1cnc2n(C)c(=O)n(C)c(=O)c12', 'RYYVLZVUVIJVGH-UHFFFAOYSA-N',
           'C8H10N4O2', 194.19, 'COCONUT', 'CNP1', '2026-11', 'CC0-1.0', 1, 1,
           'COCONUT 2026-11', '{"source_row":1}'),
          ('b', 'Caffeic acid', 'O=C(O)C=CC1=CC(O)=C(O)C=C1', 'QAIPRVGONGVQAS-DUXPYHPUSA-N',
           'C9H8O4', 180.16, 'COCONUT', 'CNP2', '2026-11', 'CC0-1.0', 1, 1,
           'COCONUT 2026-11', '{}');
        INSERT INTO phytochemical_occurrences VALUES ('o1', 'a');
        """
    )
    connection.commit()
    connection.close()
    return path


def test_source_catalog_status_and_search_are_read_only_and_bounded(coconut_source):
    before = coconut_source.read_bytes()
    status = catalog_status(coconut_source)
    assert status["available"] is True
    assert status["record_count"] == 2
    assert status["occurrence_count"] == 1
    assert status["scientific_validation"].startswith("not revalidated")
    assert status["reuse_review"].startswith("license and commercial-use fields")

    first = search_catalog(coconut_source, limit=1)
    assert first["returned"] == 1
    assert first["has_more"] is True
    assert first["items"][0]["name"] == "Caffeic acid"

    second = search_catalog(coconut_source, limit=1, offset=1)
    assert second["items"][0]["name"] == "Caffeine"
    assert second["items"][0]["occurrence_count"] == 1
    assert second["items"][0]["provenance"] == {"source_row": 1}
    assert second["items"][0]["commercial_use"] is True
    assert second["identity_or_biological_activity_claim"] == "not established by catalog identity"
    assert second["reuse_review"].startswith("license and commercial-use fields")
    assert coconut_source.read_bytes() == before


def test_search_escapes_like_wildcards_and_uses_parameterized_values(coconut_source):
    result = search_catalog(coconut_source, q="%")
    assert result["items"] == []

    result = search_catalog(coconut_source, formula="C8H10N4O2", molecular_weight_min=190, molecular_weight_max=200)
    assert [item["provider_record_id"] for item in result["items"]] == ["CNP1"]


def test_exact_record_lookup_is_bounded_provenance_preserving_and_read_only(coconut_source):
    before = coconut_source.read_bytes()
    record = get_catalog_record(coconut_source, "a")
    assert record["name"] == "Caffeine"
    assert record["provider_record_id"] == "CNP1"
    assert record["provider_version"] == "2026-11"
    assert record["provenance"] == {"source_row": 1}
    assert record["provenance_truncated"] is False
    assert record["occurrence_count"] == 1
    assert get_catalog_record(coconut_source, "missing") is None
    assert coconut_source.read_bytes() == before


def test_exact_record_lookup_bounds_oversized_source_provenance(coconut_source):
    connection = sqlite3.connect(coconut_source)
    connection.execute("UPDATE phytochemical_records SET provenance_json = ? WHERE id = 'a'", ("x" * (64 * 1024),))
    connection.commit()
    connection.close()
    record = get_catalog_record(coconut_source, "a")
    assert record["provenance"] == {}
    assert record["provenance_truncated"] is True


def test_incompatible_database_is_rejected(coconut_source):
    connection = sqlite3.connect(coconut_source)
    connection.execute("DROP TABLE phytochemical_occurrences")
    connection.commit()
    connection.close()
    with pytest.raises(CatalogUnavailable, match="required natural-product tables"):
        catalog_status(coconut_source)
    assert catalog_schema_available(coconut_source) is False


def test_schema_probe_requires_compatible_explicit_source(coconut_source):
    assert catalog_schema_available(None) is False
    assert catalog_schema_available(coconut_source) is True


def test_api_does_not_enable_or_disclose_an_unconfigured_source(monkeypatch):
    monkeypatch.setattr(phytochemicals, "get_settings", lambda: SimpleNamespace(coconut_catalog_path=None))
    assert phytochemicals.local_coconut_status() == {
        "available": False,
        "configured": False,
        "reason": "No local catalog path is configured.",
    }
    with pytest.raises(HTTPException) as exc:
        phytochemicals.search_local_coconut(
            q="", formula="", molecular_weight_min=None, molecular_weight_max=None,
            limit=50, offset=0,
        )
    assert exc.value.status_code == 503
    assert "path" not in str(exc.value.detail).lower()


def test_local_coconut_routes_require_authentication():
    from test_api_security import ASGIClient

    client = ASGIClient()
    assert client.get("/phytochemicals/coconut-local/status").status_code == 401
    assert client.get("/phytochemicals/coconut-local/records?limit=1").status_code == 401
