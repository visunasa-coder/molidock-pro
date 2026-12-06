import csv
import io
import json
import zipfile

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import PhytochemicalActivity, PhytochemicalOccurrence, PhytochemicalRecord
from app.routers.phytochemicals import search_catalog
from app.services.duke_import import LICENSE, PROVIDER, import_duke_release


def _csv(rows):
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def _archive(path):
    tables = {
        "CHEMICALS.csv": _csv([{"CHEM": "CURCUMIN", "CHEMID": "CURCUMIN", "CASNUM": "458-37-7"}]),
        "FARMACY_NEW.csv": _csv([{"FNFNUM": "1", "CHEM": "CURCUMIN", "PPCO": "RT", "REFERENCE": "R1", "CHEMID": "CURCUMIN", "AMT_HI": "0.5"}]),
        "AGGREGAC.csv": _csv([{"AGGNO": "A1", "CHEM": "CURCUMIN", "ACTIVITY": "reported activity", "DOSAGE": "raw dose", "REFERENCE": "R1"}]),
        "FNFTAX.csv": _csv([{"FNFNUM": "1", "TAXON": "Curcuma longa", "VALIDTAXNO": "123"}]),
        "PARTS.csv": _csv([{"PPCO": "RT", "PPNA": "Root"}]),
        "REFERENCES.csv": _csv([{"REFERENCE": "R1", "LONGREF": "Source citation"}]),
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zipped:
        for name, contents in tables.items():
            zipped.writestr(name, contents)


def test_duke_import_preserves_reported_occurrence_activity_and_resumes(tmp_path):
    archive, checkpoint = tmp_path / "duke.zip", tmp_path / "state.json"
    _archive(archive)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            first = import_duke_release(db, archive, checkpoint, max_rows=2, batch_size=1)
            assert first["complete"] is False
            result = import_duke_release(db, archive, checkpoint, max_rows=20, batch_size=1)
            assert result["complete"] is True
            rec = db.query(PhytochemicalRecord).filter_by(provider=PROVIDER, provider_record_id="CURCUMIN").one()
            assert rec.canonical_smiles == "" and rec.structure_validation_status == "unverified"
            assert rec.license_id == LICENSE and rec.commercial_use and rec.redistribution_allowed
            occurrence = db.query(PhytochemicalOccurrence).one()
            assert (occurrence.botanical_name, occurrence.taxon_id, occurrence.plant_part) == ("Curcuma longa", "123", "Root")
            assert occurrence.evidence_reference == "Source citation"
            activity = db.query(PhytochemicalActivity).one()
            assert activity.activity_name == "reported activity"
            assert activity.evidence_reference == "Source citation" and activity.evidence_status == "provider_reported"
            assert activity.provenance_json["reference_resolved"] is True
            catalog = search_catalog(q="CURCUMIN", botanical_name="Curcuma", formula="", provider="USDA_DUKE",
                                     molecular_weight_min=None, molecular_weight_max=None, limit=20, offset=0, db=db)
            assert catalog["returned"] == 1
            assert catalog["items"][0]["occurrences"][0]["evidence_reference"] == "Source citation"
            assert catalog["items"][0]["activities"][0]["activity_name"] == "reported activity"
            again = import_duke_release(db, archive, checkpoint)
            assert again["complete"] is True
            assert db.query(PhytochemicalRecord).filter_by(provider=PROVIDER).count() == 1
            assert db.query(PhytochemicalOccurrence).count() == db.query(PhytochemicalActivity).count() == 1
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_duke_checkpoint_is_bound_to_archive_digest(tmp_path):
    archive, checkpoint = tmp_path / "duke.zip", tmp_path / "state.json"
    _archive(archive)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            import_duke_release(db, archive, checkpoint, max_rows=1)
            state = json.loads(checkpoint.read_text())
            state["archive_sha256"] = "0" * 64
            checkpoint.write_text(json.dumps(state))
            with pytest.raises(ValueError, match="different USDA"):
                import_duke_release(db, archive, checkpoint)
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()
