import csv
import io
import zipfile

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import PhytochemicalRecord
from app.services.coconut_import import import_coconut_csv_lite


def _archive(path):
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=["identifier", "name", "canonical_smiles", "standard_inchi_key", "molecular_formula", "molecular_weight"])
    writer.writeheader()
    writer.writerow({"identifier": "CNP0001", "name": "Isomer Alpha", "canonical_smiles": "N[C@@](C)(O)C", "standard_inchi_key": "KEY-ALPHA", "molecular_formula": "C3H9NO", "molecular_weight": "75.11"})
    writer.writerow({"identifier": "CNP0002", "name": "Isomer Beta", "canonical_smiles": "N[C@](C)(O)C", "standard_inchi_key": "KEY-BETA", "molecular_formula": "C3H9NO", "molecular_weight": "75.11"})
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
        zipped.writestr("coconut_compounds.csv", output.getvalue())


def test_coconut_release_import_is_bounded_resumable_and_source_preserving(tmp_path):
    archive, checkpoint = tmp_path / "fixture.zip", tmp_path / "checkpoint.json"
    _archive(archive)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            first = import_coconut_csv_lite(db, archive, checkpoint, max_records=1, batch_size=1)
            assert first["inserted"] == 1 and first["finished"] is False
            second = import_coconut_csv_lite(db, archive, checkpoint, max_records=1, batch_size=1)
            assert second["inserted"] == 2 and second["processed_this_call"] == 1
            records = db.query(PhytochemicalRecord).filter_by(provider="COCONUT").all()
            assert {item.provider_record_id for item in records} == {"CNP0001", "CNP0002"}
            assert {item.inchikey for item in records} == {"KEY-ALPHA", "KEY-BETA"}
            assert all(item.license_id == "CC0-1.0" and item.provider_version == "2026-11" for item in records)
            completed = import_coconut_csv_lite(db, archive, checkpoint, max_records=1)
            assert completed["finished"] is True and completed["inserted"] == 2
            assert db.query(PhytochemicalRecord).count() == 2
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()
