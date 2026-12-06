from io import BytesIO
import json
from pathlib import Path

import pytest
from fastapi import BackgroundTasks, HTTPException, UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.database import Base
from app.models import DockingJob, JobStatus, User
from app.routers import blind_docking as blind_router
from app.services import files as files_service


@pytest.fixture
def context(tmp_path, monkeypatch):
    storage = tmp_path / "storage"
    settings = Settings(storage_dir=storage, database_url="", environment="development", max_parallel_cpu=2)
    monkeypatch.setattr(blind_router, "get_settings", lambda: settings)
    monkeypatch.setattr(files_service, "get_settings", lambda: settings)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    user = User(email="blind@molidockpro.example.com", full_name="Blind User", password_hash="x")
    session.add(user)
    session.commit()
    yield session, user, storage
    session.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def upload(name, data):
    return UploadFile(filename=name, file=BytesIO(data))


def boxes(n=2):
    return json.dumps([
        {"center_x": float(i * 12), "center_y": 1, "center_z": -2, "size_x": 18, "size_y": 18, "size_z": 18}
        for i in range(n)
    ])


def test_blind_docking_creates_grouped_jobs_with_independent_boxes(context, monkeypatch):
    db, user, storage = context
    scheduled = BackgroundTasks()
    result = __import__("asyncio").run(blind_router.create_blind_docking_jobs(
        scheduled,
        upload("receptor.pdbqt", b"ATOM      1  C   ALA A   1       0.000   0.000   0.000  0.00  0.00     0.000 C\n"),
        upload("ligand.pdbqt", b"ATOM      1  C   LIG A   1       1.000   1.000   1.000  0.00  0.00     0.000 C\n"),
        boxes(),
        protein_name="Target",
        ligand_name="Ligand",
        exhaustiveness=3,
        num_modes=2,
        seed=1234,
        db=db,
        user=user,
    ))
    assert result["submitted_count"] == 2
    assert result["method"].startswith("bounded blind-docking")
    rows = db.query(DockingJob).filter(DockingJob.user_id == user.id).order_by(DockingJob.created_at).all()
    assert len(rows) == 2
    assert {row.input_json["box"]["center_x"] for row in rows} == {0.0, 12.0}
    assert len({row.work_dir for row in rows}) == 2
    assert len({row.input_json["batch_id"] for row in rows}) == 1
    assert all(row.status == JobStatus.queued for row in rows)
    assert all(row.input_json["blind_docking"]["candidate_group_id"] == result["batch_id"] for row in rows)
    assert all(Path(row.input_json["protein_path"]).is_file() for row in rows)
    assert all(Path(row.input_json["ligand_path"]).is_file() for row in rows)
    assert all(row.input_json["seed"] == 1234 for row in rows)
    assert len(scheduled.tasks) == 2
    assert {task.args[0] for task in scheduled.tasks} == {row.id for row in rows}


def test_blind_docking_rejects_too_many_boxes_before_upload(context):
    db, user, _ = context
    with pytest.raises(HTTPException) as error:
        __import__("asyncio").run(blind_router.create_blind_docking_jobs(
            BackgroundTasks(), upload("r.pdbqt", b"x"), upload("l.pdbqt", b"x"), boxes(6),
            db=db, user=user,
        ))
    assert error.value.status_code == 422
    assert db.query(DockingJob).count() == 0


def test_blind_docking_rejects_duplicate_boxes(context):
    db, user, _ = context
    repeated = json.dumps([{"center_x": 1, "center_y": 2, "center_z": 3}, {"center_x": 1, "center_y": 2, "center_z": 3}])
    with pytest.raises(HTTPException, match="duplicates"):
        __import__("asyncio").run(blind_router.create_blind_docking_jobs(
            BackgroundTasks(), upload("r.pdbqt", b"x"), upload("l.pdbqt", b"x"), repeated,
            protein_name="P", ligand_name="L", exhaustiveness=8, num_modes=5, seed=None,
            db=db, user=user,
        ))
    assert db.query(DockingJob).count() == 0


def test_blind_docking_rejects_unprepared_uploads(context):
    db, user, _ = context
    with pytest.raises(HTTPException, match="prepared receptor"):
        __import__("asyncio").run(blind_router.create_blind_docking_jobs(
            BackgroundTasks(), upload("receptor.pdb", b"x"), upload("ligand.pdbqt", b"x"), boxes(1),
            protein_name="P", ligand_name="L", exhaustiveness=8, num_modes=5, seed=None,
            db=db, user=user,
        ))
    assert db.query(DockingJob).count() == 0


def test_blind_docking_enforces_quota_for_whole_group(context):
    db, user, _ = context
    for index in range(4):
        db.add(DockingJob(id=f"old-{index}", user_id=user.id, protein_name="P", ligand_name="L", status=JobStatus.failed, work_dir="/unused", input_json={}))
    db.commit()
    with pytest.raises(HTTPException) as error:
        __import__("asyncio").run(blind_router.create_blind_docking_jobs(
            BackgroundTasks(), upload("r.pdbqt", b"x"), upload("l.pdbqt", b"x"), boxes(2),
            protein_name="P", ligand_name="L", exhaustiveness=8, num_modes=5, seed=None,
            db=db, user=user,
        ))
    assert error.value.status_code == 402
    assert db.query(DockingJob).count() == 4
