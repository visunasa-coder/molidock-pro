from datetime import datetime, timezone
import asyncio
from io import BytesIO
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.database import Base
from app.models import DockingJob, JobStatus, User, ValidationBenchmarkRecord
from app.routers import validation
from app.services import files as files_service
from starlette.datastructures import UploadFile


@pytest.fixture
def validation_context(tmp_path, monkeypatch):
    storage = tmp_path / "storage"
    storage.mkdir()
    settings = Settings(storage_dir=storage)
    monkeypatch.setattr(files_service, "get_settings", lambda: settings)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = Session()
    owner = User(email="validation-owner@example.test", full_name="Owner", password_hash="x")
    other = User(email="validation-other@example.test", full_name="Other", password_hash="x")
    db.add_all([owner, other])
    db.commit()
    pose = storage / "pose.pdbqt"
    pose.write_text("REMARK genuine persisted pose\n", encoding="utf-8")
    now = datetime.now(timezone.utc)
    completed = DockingJob(
        id="job-owned", user_id=owner.id, protein_name="HIV-1 protease", ligand_name="MK1",
        status=JobStatus.completed, work_dir=str(storage / "job"), pose_path=str(pose),
        created_at=now, completed_at=now,
        result_json={
            "engine": "AutoDock Vina",
            "best_affinity_kcal_mol": -11.56,
            "provenance": {
                "input_sha256": {"protein": "a" * 64, "ligand": "b" * 64},
                "parameters": {"seed": 9, "exhaustiveness": 4},
                "software": {"engine": "AutoDock Vina", "version": "1.2.7"},
            },
        },
    )
    foreign = DockingJob(
        id="job-foreign", user_id=other.id, protein_name="Other protein", ligand_name="Other ligand",
        status=JobStatus.completed, work_dir=str(storage / "foreign"), result_json={"best_affinity_kcal_mol": -3.0},
    )
    queued = DockingJob(
        id="job-queued", user_id=owner.id, protein_name="Target", ligand_name="Compound",
        status=JobStatus.queued, work_dir=str(storage / "queued"),
    )
    db.add_all([completed, foreign, queued])
    db.commit()
    yield db, owner, other, storage
    db.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_create_record_snapshots_persisted_job_provenance_without_claiming_rmsd(validation_context):
    db, owner, _, storage = validation_context
    record = validation.create_validation_record(
        validation.BenchmarkRecordCreate(
            job_id="job-owned", title="1HSG/MK1 integrated run", category="redocking",
            dataset_identifier="PDB:1HSG", native_ligand_identifier="MK1",
        ),
        db=db,
        user=owner,
    )

    assert record["provenance"]["record_origin"] == "integrated_application_job"
    assert record["provenance"]["score_kcal_mol"] == -11.56
    assert record["provenance"]["engine_version"] == "1.2.7"
    assert record["provenance"]["input_sha256"]["protein"] == "a" * 64
    assert record["provenance"]["pose_sha256"] is not None
    assert record["provenance"]["rmsd_angstrom"] is None
    assert record["provenance"]["rmsd_status"] == "not_calculated"
    assert Path(storage / "pose.pdbqt").is_file()
    assert db.get(ValidationBenchmarkRecord, record["id"]) is not None


def test_records_are_owner_scoped_and_foreign_job_is_not_disclosed(validation_context):
    db, owner, other, _ = validation_context
    with pytest.raises(HTTPException) as exc:
        validation.create_validation_record(
            validation.BenchmarkRecordCreate(job_id="job-foreign", title="Foreign run"), db=db, user=owner
        )
    assert exc.value.status_code == 404
    created = validation.create_validation_record(
        validation.BenchmarkRecordCreate(job_id="job-owned", title="Owned result"), db=db, user=owner
    )
    assert validation.list_validation_records(db=db, user=other) == {"records": []}
    assert validation.list_validation_records(db=db, user=owner)["records"][0]["id"] == created["id"]


def test_json_export_contains_owner_scoped_persisted_provenance(validation_context):
    import json

    db, owner, other, _ = validation_context
    record = validation.create_validation_record(
        validation.BenchmarkRecordCreate(job_id="job-owned", title="Exportable run"), db=db, user=owner
    )
    response = validation.export_validation_record(record["id"], db=db, user=owner)
    payload = json.loads(response.body)
    assert response.media_type == "application/json"
    assert payload["id"] == record["id"]
    assert payload["provenance"]["job_id"] == "job-owned"
    assert payload["provenance"]["rmsd_status"] == "not_calculated"

    with pytest.raises(HTTPException) as exc:
        validation.export_validation_record(record["id"], db=db, user=other)
    assert exc.value.status_code == 404


def test_only_completed_finite_score_jobs_can_be_registered(validation_context):
    db, owner, _, _ = validation_context
    for job_id in ("job-queued",):
        with pytest.raises(HTTPException) as exc:
            validation.create_validation_record(
                validation.BenchmarkRecordCreate(job_id=job_id, title="Not completed"), db=db, user=owner
            )
        assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        validation.create_validation_record(
            validation.BenchmarkRecordCreate(job_id="job-owned", title="Invalid category", category="unknown"), db=db, user=owner
        )
    assert exc.value.status_code == 422


def test_client_cannot_submit_a_fabricated_rmsd(validation_context):
    with pytest.raises(Exception):
        validation.BenchmarkRecordCreate(job_id="job-owned", title="Claimed RMSD", rmsd_angstrom=0.2)


def test_migration_metadata_contains_registry_and_provenance_contract():
    table = ValidationBenchmarkRecord.__table__
    assert table.name == "validation_benchmark_records"
    assert {"user_id", "job_id", "provenance_json", "created_at"} <= set(table.columns.keys())
    assert any(constraint.name == "uq_validation_benchmark_job" for constraint in table.constraints)
    assert "ck_validation_benchmark_category" in {constraint.name for constraint in table.constraints}

    engine = create_engine("sqlite://")
    try:
        Base.metadata.create_all(engine, tables=[table])
        assert inspect(engine).has_table("validation_benchmark_records")
    finally:
        engine.dispose()


def _ethane_sdf() -> bytes:
    return (
        "Ethane reference\n  MoliDock test\n\n"
        "  2  1  0  0  0  0            999 V2000\n"
        "    0.0000    0.0000    0.0000 C   0  0\n"
        "    1.5000    0.0000    0.0000 C   0  0\n"
        "  1  2  1  0\nM  END\n$$$$\n"
    ).encode("utf-8")


def _pdbqt_atom(serial: int, name: str, x: float) -> str:
    prefix = f"ATOM  {serial:5d}  {name:<3s} LIG A   1".ljust(30)
    coords = "".join(f"{value:8.3f}" for value in (x, 0.0, 0.0))
    return prefix + coords + "  0.00  0.00    +0.000 C "


def test_rmsd_upload_calculates_owned_pose_in_receptor_frame_and_persists(validation_context):
    db, owner, _, storage = validation_context
    record = validation.create_validation_record(
        validation.BenchmarkRecordCreate(job_id="job-owned", title="Integrated RMSD test"),
        db=db,
        user=owner,
    )
    ligand_input = storage / "job" / "inputs" / "ligand.pdbqt"
    pose = storage / "job" / "outputs" / "pose.pdbqt"
    ligand_input.parent.mkdir(parents=True)
    pose.parent.mkdir(parents=True)
    ligand_input.write_text("\n".join([_pdbqt_atom(1, "C1", 0.0), _pdbqt_atom(2, "C2", 1.5)]) + "\n", encoding="utf-8")
    pose.write_text("\n".join([_pdbqt_atom(1, "C1", 10.0), _pdbqt_atom(2, "C2", 11.5)]) + "\n", encoding="utf-8")
    job = db.get(DockingJob, "job-owned")
    job.input_json = {"ligand_path": str(ligand_input)}
    job.pose_path = str(pose)
    db.commit()

    result = asyncio.run(validation.calculate_validation_record_rmsd(
        record["id"], UploadFile(filename="native.sdf", file=BytesIO(_ethane_sdf())), True, db, owner
    ))

    provenance = result["provenance"]
    assert provenance["rmsd_status"] == "calculated"
    assert provenance["rmsd_angstrom"] == 10.0
    assert provenance["coordinate_frame"] == "receptor frame preserved; no rigid-body fitting"
    assert provenance["reference_ligand"]["sha256"]
    reference_path = Path(provenance["reference_ligand"]["path"])
    assert not reference_path.is_absolute()
    assert "validation" in reference_path.parts
    assert len(validation.list_validation_records(db=db, user=owner)["records"]) == 1


def test_rmsd_endpoint_is_owner_scoped_and_records_unmappable_failure(validation_context):
    db, owner, other, storage = validation_context
    foreign = validation.create_validation_record(
        validation.BenchmarkRecordCreate(job_id="job-foreign", title="Foreign record"),
        db=db,
        user=other,
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(validation.calculate_validation_record_rmsd(
            foreign["id"], UploadFile(filename="native.sdf", file=BytesIO(_ethane_sdf())), True, db, owner
        ))
    assert exc.value.status_code == 404

    owned = validation.create_validation_record(
        validation.BenchmarkRecordCreate(job_id="job-owned", title="Unmappable record"),
        db=db,
        user=owner,
    )
    ligand_input = storage / "ordered.pdbqt"
    pose = storage / "ordered-pose.pdbqt"
    ligand_input.write_text("\n".join([_pdbqt_atom(1, "O1", 0.0)[:-2] + "O ", _pdbqt_atom(2, "C2", 1.5)]) + "\n", encoding="utf-8")
    pose.write_text(ligand_input.read_text(encoding="utf-8"), encoding="utf-8")
    job = db.get(DockingJob, "job-owned")
    job.input_json = {"ligand_path": str(ligand_input)}
    job.pose_path = str(pose)
    db.commit()

    result = asyncio.run(validation.calculate_validation_record_rmsd(
        owned["id"], UploadFile(filename="native.sdf", file=BytesIO(_ethane_sdf())), True, db, owner
    ))
    assert result["provenance"]["rmsd_status"] == "failed"
    assert result["provenance"]["rmsd_angstrom"] is None
    assert "Coordinate-anchored mapping" in result["provenance"]["rmsd_failure_reason"]
