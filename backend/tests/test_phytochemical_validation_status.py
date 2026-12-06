import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import PhytochemicalRecord, User
from app.routers.phytochemicals import CatalogIngest, ingest_catalog_record, search_catalog
from app.services.coconut_import import apply_coconut_validation_report


def _record(db: Session, record_id: str, name: str) -> PhytochemicalRecord:
    payload = CatalogIngest(
        name=name,
        canonical_smiles="CCO",
        provider="COCONUT",
        provider_record_id=record_id,
        provider_version="2026-11",
        license_id="CC0-1.0",
        commercial_use=True,
        redistribution_allowed=True,
        attribution="COCONUT curated dataset, November 2026 (CC0-1.0)",
    )
    ingest_catalog_record(payload, db, User(id=1))
    return db.query(PhytochemicalRecord).filter_by(provider_record_id=record_id).one()


def test_complete_audit_marks_invalid_records_and_catalog_search_excludes_them():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            db.add(User(id=1, email="admin@example.org", password_hash="test"))
            db.flush()
            valid = _record(db, "CNP-VALID", "Valid structure")
            invalid = _record(db, "CNP-INVALID", "Invalid structure")
            assert valid.structure_validation_status == "unverified"
            report = {
                "archive_release": "2026-11",
                "records_seen": 2,
                "invalid_smiles": 1,
                "invalid_record_examples": ["CNP-INVALID"],
            }

            result = apply_coconut_validation_report(db, report)
            db.commit()

            assert result["records_validated"] == 1
            assert result["records_invalid"] == 1
            assert valid.structure_validation_status == "valid"
            assert invalid.structure_validation_status == "invalid"
            visible = search_catalog(
                q="Valid", botanical_name="", formula="", provider="COCONUT",
                molecular_weight_min=None, molecular_weight_max=None, limit=50, offset=0, db=db,
            )
            assert [item["provider_record_id"] for item in visible["items"]] == ["CNP-VALID"]
            assert visible["items"][0]["structure_validation_status"] == "valid"
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_audit_report_must_match_complete_release_before_any_update():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            db.add(User(id=1, email="admin@example.org", password_hash="test"))
            db.flush()
            record = _record(db, "CNP-VALID", "Valid structure")
            with pytest.raises(ValueError, match="record count"):
                apply_coconut_validation_report(db, {
                    "archive_release": "2026-11",
                    "records_seen": 2,
                    "invalid_smiles": 0,
                    "invalid_record_examples": [],
                })
            db.rollback()
            db.refresh(record)
            assert record.structure_validation_status == "unverified"
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()
