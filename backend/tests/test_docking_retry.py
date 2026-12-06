import hashlib
from pathlib import Path

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.database import Base
from app.models import DockingJob, JobStatus, User
from app.routers import docking as docking_router
from app.services import files as files_service


@pytest.fixture
def retry_context(tmp_path, monkeypatch):
    storage = tmp_path / "storage"
    settings = Settings(storage_dir=storage, environment="development")
    monkeypatch.setattr(docking_router, "get_settings", lambda: settings)
    monkeypatch.setattr(files_service, "get_settings", lambda: settings)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = Session()
    user = User(email="retry@molidockpro.example.com", full_name="Retry User", password_hash="x")
    db.add(user)
    db.commit()
    source_dir = storage / "jobs" / "previous" / "inputs"
    source_dir.mkdir(parents=True)
    protein = source_dir / "protein.pdbqt"
    ligand = source_dir / "ligand.pdbqt"
    protein.write_text("ATOM receptor\n")
    ligand.write_text("ATOM ligand\n")
    previous = DockingJob(
        id="previous",
        user_id=user.id,
        protein_name="Target",
        ligand_name="Compound",
        status=JobStatus.failed,
        work_dir=str(source_dir.parent.parent),
        input_json={
            "protein_path": str(protein), "ligand_path": str(ligand),
            "protein_sha256": "old", "ligand_sha256": "old",
            "box": {"center_x": 0, "center_y": 0, "center_z": 0, "size_x": 20, "size_y": 20, "size_z": 20, "exhaustiveness": 4, "num_modes": 2},
        },
    )
    db.add(previous)
    db.commit()
    yield db, user, previous, protein.read_bytes(), ligand.read_bytes(), storage
    db.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_retry_creates_fresh_owned_job_and_preserves_original_inputs(retry_context, monkeypatch):
    db, user, previous, protein_bytes, ligand_bytes, storage = retry_context
    scheduled = []
    monkeypatch.setattr(docking_router, "execute_docking_job", lambda job_id: scheduled.append(job_id))
    background = BackgroundTasks()

    retried = docking_router.retry_docking_job(previous.id, background, db=db, user=user)

    assert retried.id != previous.id
    assert retried.status == JobStatus.queued
    assert retried.protein_name == previous.protein_name
    assert retried.ligand_name == previous.ligand_name
    new_job = db.get(DockingJob, retried.id)
    new_protein = __import__("pathlib").Path(new_job.input_json["protein_path"])
    new_ligand = __import__("pathlib").Path(new_job.input_json["ligand_path"])
    assert new_protein.read_bytes() == protein_bytes
    assert new_ligand.read_bytes() == ligand_bytes
    assert new_job.input_json["protein_sha256"] == hashlib.sha256(protein_bytes).hexdigest()
    assert new_job.input_json["ligand_sha256"] == hashlib.sha256(ligand_bytes).hexdigest()
    assert Path(new_protein).is_relative_to(storage.resolve())
    assert Path(new_ligand).is_relative_to(storage.resolve())
    assert previous.status == JobStatus.failed
    assert len(background.tasks) == 1 and background.tasks[0].args == (retried.id,)


def test_retry_rejects_completed_job(retry_context):
    db, user, previous, *_ = retry_context
    previous.status = JobStatus.completed
    db.commit()
    with pytest.raises(HTTPException) as error:
        docking_router.retry_docking_job(previous.id, BackgroundTasks(), db=db, user=user)
    assert error.value.status_code == 409



