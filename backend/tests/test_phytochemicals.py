from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import PhytochemicalActivity, PhytochemicalOccurrence, PhytochemicalRecord, User
from app.routers.phytochemicals import CatalogIngest, OccurrenceInput, ingest_catalog_record, search_catalog, PROVIDER_POLICIES


def test_catalog_preserves_source_records_and_filters_nonredistributable_data():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            admin = User(email="platform@example.org", password_hash="test")
            db.add(admin)
            db.flush()
            source_a = CatalogIngest(
                name="Example natural product", canonical_smiles="C[C@H](O)C",
                inchikey="AAAA-BBBB-CCCC", molecular_formula="C4H10O", molecular_weight=74.12,
                provider="COCONUT", provider_record_id="CNP-1", provider_version="2026-11",
                license_id="CC0-1.0", commercial_use=True, redistribution_allowed=True,
                attribution="COCONUT 2026-11 curated dataset", provenance={"url": "https://coconut.naturalproducts.net/download"},
                occurrences=[OccurrenceInput(botanical_name="Plantus example", taxon_id="123", plant_part="leaf",
                                             provider_occurrence_id="occ-1", evidence_reference="PMID:1")],
            )
            source_b = source_a.model_copy(update={"provider_record_id": "CNP-2", "name": "Same connectivity, separate source record", "occurrences": []})
            restricted = source_a.model_copy(update={"provider_record_id": "restricted-1", "redistribution_allowed": False,
                                                     "attribution": "", "occurrences": []})
            noncommercial = source_a.model_copy(update={"provider_record_id": "noncommercial-1", "commercial_use": False, "occurrences": []})
            first = ingest_catalog_record(source_a, db, admin)
            second = ingest_catalog_record(source_b, db, admin)
            hidden = ingest_catalog_record(restricted, db, admin)
            noncommercial_hidden = ingest_catalog_record(noncommercial, db, admin)

            assert first["id"] != second["id"]
            first_page = search_catalog(q="", botanical_name="", formula="", provider="COCONUT",
                                        molecular_weight_min=None, molecular_weight_max=None, limit=1, offset=0, db=db)
            assert first_page["returned"] == 1
            assert first_page["has_more"] is True
            assert first_page["next_offset"] == 1
            second_page = search_catalog(q="", botanical_name="", formula="", provider="COCONUT",
                                         molecular_weight_min=None, molecular_weight_max=None, limit=1, offset=1, db=db)
            assert second_page["returned"] == 1
            assert second_page["has_more"] is False
            assert second_page["next_offset"] is None
            assert first_page["items"][0]["id"] != second_page["items"][0]["id"]
            result = search_catalog(q="Example", botanical_name="Plantus", formula="", provider="",
                                    molecular_weight_min=None, molecular_weight_max=None, limit=50, offset=0, db=db)
            assert result["returned"] == 1
            assert result["items"][0]["provider_record_id"] == "CNP-1"
            assert result["items"][0]["occurrences"][0]["plant_part"] == "leaf"
            db.add(PhytochemicalActivity(record_id=first["id"], provider="USDA_DUKE", provider_activity_id="A1",
                                         activity_name="provider-reported activity", dosage_or_observation="reported dose",
                                         evidence_reference="Source citation", evidence_status="provider_reported",
                                         provenance_json={"reference_resolved": False}))
            db.commit()
            result = search_catalog(q="Example", botanical_name="Plantus", formula="", provider="",
                                    molecular_weight_min=None, molecular_weight_max=None, limit=50, offset=0, db=db)
            assert result["items"][0]["activities"][0]["activity_name"] == "provider-reported activity"
            assert result["items"][0]["activities"][0]["provenance"]["reference_resolved"] is False
            assert search_catalog(q="restricted-1", botanical_name="", formula="", provider="",
                                  molecular_weight_min=None, molecular_weight_max=None, limit=50, offset=0, db=db)["returned"] == 0
            assert db.query(PhytochemicalRecord).count() == 4
            assert db.query(PhytochemicalOccurrence).count() == 1
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_catalog_updates_are_idempotent_for_provider_record_identity():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            record = CatalogIngest(name="Curcumin", canonical_smiles="COc1cc", inchikey="KEY-A", molecular_formula="C21H20O6",
                                   provider="COCONUT", provider_record_id="CNP-969516", provider_version="2026-11", license_id="CC0-1.0",
                                   commercial_use=True, redistribution_allowed=True, attribution="COCONUT 2026-11 curated dataset")
            first = ingest_catalog_record(record, db, User(id=1),)
            revised = record.model_copy(update={"provider_version": "2026-11", "molecular_formula": "C21H20O6"})
            second = ingest_catalog_record(revised, db, User(id=1),)
            assert first["id"] == second["id"]
            assert db.query(PhytochemicalRecord).count() == 1
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_unreviewed_pubchem_terms_cannot_be_marked_commercial_or_redistributable():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            admin = User(id=1, email="admin@example.org", password_hash="test")
            db.add(admin); db.commit()
            payload = CatalogIngest(name="Source-controlled record", provider="PubChem", provider_record_id="CID-1",
                                    license_id="unknown-contributor-license", commercial_use=True,
                                    redistribution_allowed=True, attribution="PubChem")
            from fastapi import HTTPException
            import pytest
            with pytest.raises(HTTPException) as exc:
                ingest_catalog_record(payload, db, admin)
            assert exc.value.status_code == 403
            assert db.query(PhytochemicalRecord).count() == 0
            assert PROVIDER_POLICIES["COCONUT"]["verified_release"] == "2026-11"
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()
