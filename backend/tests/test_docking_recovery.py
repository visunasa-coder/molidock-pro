import asyncio
import subprocess

import pytest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.database import Base
from app.models import DockingJob, JobStatus, User
from app.services import docking


def test_recovery_fails_only_stale_running_and_returns_queued_jobs(tmp_path, monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    monkeypatch.setattr(docking, "SessionLocal", Session)
    db = Session()
    user = User(email="recovery@example.test", full_name="Recovery", password_hash="x")
    db.add(user)
    db.commit()
    old = datetime.now(timezone.utc) - timedelta(minutes=5)
    stale = DockingJob(id="stale", user_id=user.id, protein_name="P", ligand_name="L", status=JobStatus.running, work_dir=str(tmp_path), updated_at=old)
    fresh = DockingJob(id="fresh", user_id=user.id, protein_name="P", ligand_name="L", status=JobStatus.running, work_dir=str(tmp_path))
    queued = DockingJob(id="queued", user_id=user.id, protein_name="P", ligand_name="L", status=JobStatus.queued, work_dir=str(tmp_path))
    db.add_all([stale, fresh, queued])
    db.commit()

    queued_ids = docking.recover_docking_jobs_once(stale_after_seconds=90)

    db.expire_all()
    assert queued_ids == ["queued"]
    assert db.get(DockingJob, "stale").status == JobStatus.failed
    assert "heartbeat expired" in db.get(DockingJob, "stale").error_message
    assert db.get(DockingJob, "fresh").status == JobStatus.running
    assert db.get(DockingJob, "queued").status == JobStatus.queued
    db.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_docking_job_persists_and_releases_output_storage_reservation(tmp_path, monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    monkeypatch.setattr(docking, "SessionLocal", Session)
    settings = Settings(storage_dir=tmp_path / "storage", database_url="sqlite://", job_timeout_seconds=60)
    user_id = None
    with Session() as db:
        user = User(email="storage-reserved-docking@example.test", full_name="Storage User", password_hash="x")
        db.add(user)
        db.commit()
        user_id = user.id
        db.add(DockingJob(id="reserved-output", user_id=user.id, protein_name="P", ligand_name="L", status=JobStatus.queued,
                          work_dir=str(tmp_path / "job"), input_json={}))
        db.commit()

    held = []
    released = []
    monkeypatch.setattr(docking, "require_admission", lambda *_args: {"admitted": True, "cpu_threads": 2, "memory_limit_bytes": 1024**3})
    monkeypatch.setattr(docking, "reserve_managed_write", lambda *args, **kwargs: held.append((args, kwargs)) or "storage-reservation-id")
    monkeypatch.setattr(docking, "release_managed_write", lambda identifier: released.append(identifier))

    def claim(db, job_id):
        job = db.get(DockingJob, job_id)
        job.status = JobStatus.running
        db.commit()
        return job

    class Pipeline:
        def __init__(self, _settings):
            pass

        def run(self, _job):
            return {"pose_path": "pose.pdbqt", "report_path": "report.md", "log_path": "vina.log", "result_json_path": "result.json"}

    monkeypatch.setattr(docking, "claim_queued_job", claim)
    monkeypatch.setattr(docking, "DockingPipeline", Pipeline)
    try:
        docking._execute_docking_job_with_slot("reserved-output", settings)
        with Session() as db:
            job = db.get(DockingJob, "reserved-output")
            assert job.status == JobStatus.completed
            assert job.user_id == user_id
        assert held[0][1]["purpose"] == "docking-job-output-and-preparation"
        assert held[0][1]["owner_id"] == user_id
        assert held[0][0][1] >= 128 * 1024**2
        assert released == ["storage-reservation-id"]
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_heartbeat_updates_only_a_running_job(tmp_path, monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    monkeypatch.setattr(docking, "SessionLocal", Session)
    db = Session()
    user = User(email="heartbeat@example.test", full_name="Heartbeat", password_hash="x")
    db.add(user)
    db.commit()
    running = DockingJob(id="running", user_id=user.id, protein_name="P", ligand_name="L", status=JobStatus.running, work_dir=str(tmp_path))
    queued = DockingJob(id="queued", user_id=user.id, protein_name="P", ligand_name="L", status=JobStatus.queued, work_dir=str(tmp_path))
    db.add_all([running, queued])
    db.commit()

    assert docking._refresh_job_heartbeat("running") is True
    assert docking._refresh_job_heartbeat("queued") is False
    db.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_application_lifespan_redispatches_durable_queued_jobs(monkeypatch):
    from app import main

    dispatched = []
    monkeypatch.setattr(main, "startup", lambda: True)
    monkeypatch.setattr(main, "recover_docking_jobs_once", lambda: ["persisted-job"])
    monkeypatch.setattr(main, "execute_docking_job", lambda job_id: dispatched.append(job_id))

    async def exercise_lifespan():
        async with main.lifespan(main.app):
            for _ in range(100):
                if dispatched:
                    break
                await asyncio.sleep(0.01)

    asyncio.run(exercise_lifespan())
    assert dispatched == ["persisted-job"]


def test_long_running_engine_command_refreshes_its_heartbeat(monkeypatch):
    class SlowCommand:
        returncode = 0

        def __init__(self):
            self.poll_result = None
            self.calls = 0

        def communicate(self, timeout=None):
            self.calls += 1
            if self.calls == 1:
                raise subprocess.TimeoutExpired("vina", timeout)
            return "finished", ""

        def poll(self):
            return self.poll_result

    process = SlowCommand()
    heartbeats = []
    monkeypatch.setattr(docking.subprocess, "Popen", lambda *args, **kwargs: process)
    monkeypatch.setattr(docking, "_refresh_job_heartbeat", lambda job_id: heartbeats.append(job_id) or True)
    pipeline = docking.DockingPipeline(Settings(job_timeout_seconds=60))
    pipeline.job_id = "running-job"

    completed = pipeline._run_command(["vina"], "test engine")

    assert heartbeats == ["running-job"]
    assert completed.stdout == "finished"


def test_engine_process_stops_if_job_heartbeat_cannot_be_confirmed(monkeypatch):
    class SlowCommand:
        returncode = -15

        def __init__(self):
            self.calls = 0
            self.terminated = False

        def communicate(self, timeout=None):
            self.calls += 1
            if self.calls == 1:
                raise subprocess.TimeoutExpired("vina", timeout)
            return "", ""

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

    process = SlowCommand()
    monkeypatch.setattr(docking.subprocess, "Popen", lambda *args, **kwargs: process)

    def fail_heartbeat(_job_id):
        raise OSError("database connection unavailable")

    monkeypatch.setattr(docking, "_refresh_job_heartbeat", fail_heartbeat)
    pipeline = docking.DockingPipeline(Settings(job_timeout_seconds=60))
    pipeline.job_id = "running-job"

    with pytest.raises(RuntimeError, match="heartbeat could not be confirmed"):
        pipeline._run_command(["vina"], "test engine")

    assert process.terminated is True
    assert process.calls == 2


def test_competing_workers_cannot_claim_the_same_queued_job(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    database_path = tmp_path / "competing-workers.sqlite"
    engine = create_engine(
        f"sqlite:///{database_path}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with Session() as db:
        user = User(email="claim-race@example.test", full_name="Claim race", password_hash="x")
        db.add(user)
        db.commit()
        job = DockingJob(
            id="one-queued-job", user_id=user.id, protein_name="P", ligand_name="L",
            status=JobStatus.queued, work_dir=str(tmp_path),
        )
        db.add(job)
        db.commit()

    def competing_claim(_worker_number):
        with Session() as db:
            claimed = docking.claim_queued_job(db, "one-queued-job")
            return claimed.id if claimed else None

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(competing_claim, (1, 2)))
        assert outcomes.count("one-queued-job") == 1
        assert outcomes.count(None) == 1
        assert competing_claim(3) is None
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()
