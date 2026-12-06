from datetime import datetime, timezone

from sqlalchemy import create_engine, update
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import DockingJob, JobStatus, ScientificResourceLease, User
from app.services.docking import claim_queued_job


def test_persistent_lease_serializes_claims_and_releases_on_terminal_status() -> None:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        user = User(email="resource-lease@example.test", password_hash="x")
        db.add(user)
        db.flush()
        first = DockingJob(user_id=user.id, protein_name="P", ligand_name="L", work_dir="/test/1")
        second = DockingJob(user_id=user.id, protein_name="P", ligand_name="L", work_dir="/test/2")
        db.add_all([first, second])
        db.commit()

        assert claim_queued_job(db, first.id) is not None
        assert claim_queued_job(db, second.id) is None
        db.refresh(second)
        assert second.status is JobStatus.queued
        lease = db.get(ScientificResourceLease, "heavy")
        assert lease.job_id == first.id

        db.execute(update(DockingJob).where(DockingJob.id == first.id).values(status=JobStatus.completed))
        db.execute(update(ScientificResourceLease).where(ScientificResourceLease.slot_name == "heavy").values(job_id=None, updated_at=datetime.now(timezone.utc)))
        db.commit()
        assert claim_queued_job(db, second.id) is not None
    Base.metadata.drop_all(engine)
    engine.dispose()
