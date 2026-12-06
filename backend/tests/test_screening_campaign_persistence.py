from pathlib import Path
from types import SimpleNamespace
import hashlib

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.database import Base
from app.models import CompoundRecord, DockingJob, JobStatus, Plan, ScreeningCampaign, ScreeningCampaignItem, User
from app.services.screening_campaigns import advance_campaign, claim_campaign, rank_campaign_candidates


def test_campaign_durably_dispatches_bounded_jobs_and_resumes_progress(tmp_path: Path):
    storage = tmp_path / "storage"
    source_dir = storage / "jobs" / "source" / "inputs"
    source_dir.mkdir(parents=True)
    receptor = source_dir / "receptor.pdbqt"
    receptor.write_text("ATOM      1  C   ALA A   1       1.000   1.000   1.000  1.00  0.00    C\n", encoding="utf-8")
    prepared_dir = storage / "jobs" / "source" / "prepared"
    prepared_dir.mkdir(parents=True)
    prepared_receptor = prepared_dir / "receptor.pdbqt"
    prepared_receptor.write_text("ATOM      1  C   ALA A   1       2.000   2.000   2.000  1.00  0.00    C\n", encoding="utf-8")
    prepared_hash = hashlib.sha256(prepared_receptor.read_bytes()).hexdigest()
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    settings = SimpleNamespace(storage_dir=storage, max_parallel_cpu=1, max_concurrent_docking_jobs=1)
    try:
        with Session(engine, expire_on_commit=False) as db:
            owner = User(email="campaign-owner@example.org", password_hash="test", plan=Plan.lab)
            db.add(owner)
            db.flush()
            source = DockingJob(id="source-job", user_id=owner.id, protein_name="Reviewed receptor", ligand_name="reference",
                                status=JobStatus.completed, input_json={"protein_path": str(receptor), "protein_sha256": "a"*64,
                                                                        "box": {"center_x": 1, "center_y": 1, "center_z": 1,
                                                                                "size_x": 20, "size_y": 20, "size_z": 20,
                                                                                "exhaustiveness": 1, "num_modes": 2}},
                                result_json={"receptor_path": str(prepared_receptor),
                                             "preparation": {"receptor": {"prepared_sha256": prepared_hash}}},
                                work_dir=str(storage / "jobs" / "source"))
            compounds = [CompoundRecord(user_id=owner.id, name=f"Cmp {i}", input_smiles="CCO", canonical_smiles=smi,
                                         source="test", source_identifier=str(i), descriptor_json={})
                         for i, smi in enumerate(("CCO", "CCN"), start=1)]
            db.add(source)
            db.add_all(compounds)
            db.flush()
            campaign = ScreeningCampaign(user_id=owner.id, title="two-compound test", status="queued", source_job_id=source.id,
                                         target_review_json={"target_id": "T1"}, compound_ids_json=[c.id for c in compounds],
                                         parameters_json={"box": source.input_json["box"], "max_concurrent_jobs": 1},
                                         resource_estimate_json={"pair_count": 2}, resource_approval_json={"approved": True})
            db.add(campaign)
            db.commit()

            assert claim_campaign(db, campaign.id, worker_id="worker-a") is True
            assert claim_campaign(db, campaign.id, worker_id="worker-b") is False
            advance_campaign(db, campaign.id, settings=settings, worker_id="worker-a")
            items = db.execute(select(ScreeningCampaignItem).where(ScreeningCampaignItem.campaign_id == campaign.id)).scalars().all()
            assert len(items) == 1
            first_job = db.get(DockingJob, items[0].job_id)
            assert first_job.status == JobStatus.queued
            assert first_job.input_json["screening_campaign_id"] == campaign.id
            assert Path(first_job.input_json["ligand_path"]).is_file()
            assert first_job.input_json["protein_sha256"] == prepared_hash
            assert Path(first_job.input_json["protein_path"]).read_bytes() == prepared_receptor.read_bytes()
            assert db.get(ScreeningCampaign, campaign.id).execution_cursor == 1

            first_job.status = JobStatus.completed
            first_job.result_json = {"best_affinity_kcal_mol": -7.1, "modes": [], "provenance": {}}
            db.commit()
            advance_campaign(db, campaign.id, settings=settings, worker_id="worker-a")
            items = db.execute(select(ScreeningCampaignItem).where(ScreeningCampaignItem.campaign_id == campaign.id).order_by(ScreeningCampaignItem.created_at)).scalars().all()
            assert len(items) == 2
            assert items[0].status == "completed"
            second_job = db.get(DockingJob, items[1].job_id)
            second_job.status = JobStatus.completed
            second_job.result_json = {"best_affinity_kcal_mol": -8.2, "modes": [], "provenance": {}}
            db.commit()
            advance_campaign(db, campaign.id, settings=settings, worker_id="worker-a")
            db.refresh(campaign)
            assert campaign.status == "completed"
            ranked = rank_campaign_candidates(db.execute(select(ScreeningCampaignItem).where(ScreeningCampaignItem.campaign_id == campaign.id)).scalars().all())
            assert [row["affinity_kcal_mol"] for row in ranked] == [-8.2, -7.1]
            assert all("probability" not in row for row in ranked)
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()
