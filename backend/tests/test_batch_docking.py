import asyncio
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks, HTTPException, UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import DockingJob, Plan, User
from app.routers import docking
from app.services import files, subscriptions
from app.services.docking import derive_vina_seed


def setup_batch_context(tmp_path: Path, monkeypatch, *, upload_limit: int = 1024) -> tuple:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = Session(engine)
    user = User(
        email="batch-researcher@example.org",
        password_hash="test-hash",
        plan=Plan.free,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    settings = SimpleNamespace(
        storage_dir=tmp_path,
        max_parallel_cpu=2,
        upload_limit_bytes=upload_limit,
        max_upload_mb=max(1, upload_limit // (1024 * 1024)),
        free_monthly_jobs=20,
        pro_monthly_jobs=100,
        lab_monthly_jobs=1000,
    )
    monkeypatch.setattr(docking, "get_settings", lambda: settings)
    monkeypatch.setattr(files, "get_settings", lambda: settings)
    monkeypatch.setattr(subscriptions, "get_settings", lambda: settings)
    return engine, db, user, settings


def upload(filename: str, body: bytes) -> UploadFile:
    return UploadFile(filename=filename, file=BytesIO(body))


def run_batch(db, user, protein, ligands, background_tasks):
    return asyncio.run(
        docking.create_batch_docking_jobs(
            background_tasks=background_tasks,
            protein_file=protein,
            ligand_files=ligands,
            protein_name="Target",
            center_x=0,
            center_y=0,
            center_z=0,
            size_x=20,
            size_y=20,
            size_z=20,
            exhaustiveness=16,
            num_modes=10,
            seed=None,
            db=db,
            user=user,
        )
    )


def test_batch_docking_creates_bounded_owner_jobs_with_shared_receptor(tmp_path, monkeypatch) -> None:
    engine, db, user, _settings = setup_batch_context(tmp_path, monkeypatch)
    background_tasks = BackgroundTasks()
    try:
        result = run_batch(
            db,
            user,
            upload("receptor.pdbqt", b"receptor"),
            [upload("same.sdf", b"ligand one"), upload("same.sdf", b"ligand two")],
            background_tasks,
        )

        assert result["submitted_count"] == 2
        assert len(result["jobs"]) == 2
        assert {job.batch_id for job in result["jobs"]} == {result["batch_id"]}
        assert {job.batch_index for job in result["jobs"]} == {1, 2}
        assert {job.batch_size for job in result["jobs"]} == {2}
        assert len(background_tasks.tasks) == 2
        jobs = db.query(DockingJob).filter(DockingJob.user_id == user.id).all()
        assert len(jobs) == 2
        first, second = jobs
        assert first.input_json["batch_id"] == result["batch_id"]
        assert second.input_json["batch_id"] == result["batch_id"]
        assert first.input_json["protein_path"] == second.input_json["protein_path"]
        assert first.input_json["protein_sha256"] == second.input_json["protein_sha256"]
        assert first.input_json["ligand_path"] != second.input_json["ligand_path"]
        assert Path(first.input_json["ligand_path"]).read_bytes() != Path(second.input_json["ligand_path"]).read_bytes()
        assert {job.input_json["batch_index"] for job in jobs} == {1, 2}
        assert all(job.input_json["seed"] == derive_vina_seed(job.id, job.input_json) for job in jobs)
        assert {job.seed for job in result["jobs"]} == {job.input_json["seed"] for job in jobs}
    finally:
        db.close()
        engine.dispose()


def test_batch_quota_is_checked_before_storage_is_created(tmp_path, monkeypatch) -> None:
    engine, db, user, settings = setup_batch_context(tmp_path, monkeypatch)
    settings.free_monthly_jobs = 1
    try:
        with pytest.raises(HTTPException) as error:
            run_batch(
                db,
                user,
                upload("receptor.pdbqt", b"receptor"),
                [upload("one.sdf", b"one"), upload("two.sdf", b"two")],
                BackgroundTasks(),
            )

        assert error.value.status_code == 402
        assert not (tmp_path / "users").exists()
        assert db.query(DockingJob).filter(DockingJob.user_id == user.id).count() == 0
    finally:
        db.close()
        engine.dispose()


def test_batch_failure_cleans_partial_uploads_and_does_not_create_jobs(tmp_path, monkeypatch) -> None:
    engine, db, user, _settings = setup_batch_context(tmp_path, monkeypatch)
    batches_dir = tmp_path / "users" / str(user.id) / "batches"
    try:
        with pytest.raises(HTTPException) as error:
            run_batch(
                db,
                user,
                upload("receptor.pdbqt", b"receptor"),
                [upload("valid.sdf", b"valid"), upload("invalid.exe", b"not a ligand")],
                BackgroundTasks(),
            )

        assert error.value.status_code == 400
        assert list(batches_dir.iterdir()) == []
        assert db.query(DockingJob).filter(DockingJob.user_id == user.id).count() == 0
    finally:
        db.close()
        engine.dispose()


def test_batch_upload_limit_applies_to_combined_files(tmp_path, monkeypatch) -> None:
    engine, db, user, _settings = setup_batch_context(tmp_path, monkeypatch, upload_limit=12)
    batches_dir = tmp_path / "users" / str(user.id) / "batches"
    try:
        with pytest.raises(HTTPException) as error:
            run_batch(
                db,
                user,
                upload("receptor.pdbqt", b"123456"),
                [upload("one.sdf", b"1234"), upload("two.sdf", b"5678")],
                BackgroundTasks(),
            )

        assert error.value.status_code == 413
        assert list(batches_dir.iterdir()) == []
        assert db.query(DockingJob).filter(DockingJob.user_id == user.id).count() == 0
    finally:
        db.close()
        engine.dispose()
