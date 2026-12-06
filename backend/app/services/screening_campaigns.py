"""Durable, bounded campaign orchestration on top of the docking job queue."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from dataclasses import asdict, dataclass
import hashlib
import math
import re
import shutil
import socket
from typing import Protocol, Sequence
import uuid
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import CompoundRecord, DockingJob, JobStatus, ScreeningCampaign, ScreeningCampaignItem, User
from app.services.docking import cancel_running_process, derive_vina_seed
from app.services.subscriptions import ensure_can_start_jobs


SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
MAX_TARGETS_PER_CAMPAIGN = 32
MAX_PLANNED_PAIRS_PER_PAGE = 100


@dataclass(frozen=True)
class PreparedReceptorRef:
    target_id: str
    storage_key: str
    sha256: str
    mechanism_reviewed: bool
    druggability_reviewed: bool
    structure_reviewed: bool
    researcher_approved: bool


@dataclass(frozen=True)
class PreparedLigandRef:
    compound_id: str
    storage_key: str
    sha256: str


class CompoundLibraryAdapter(Protocol):
    def list_prepared_page(self, *, owner_id: str, after_compound_id: str | None, limit: int) -> Sequence[PreparedLigandRef]: ...


@dataclass(frozen=True)
class ScreeningCursor:
    target_index: int = 0
    after_compound_id: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class ScreeningPair:
    target_id: str
    compound_id: str
    receptor_storage_key: str
    receptor_sha256: str
    ligand_storage_key: str
    ligand_sha256: str
    idempotency_key: str


@dataclass(frozen=True)
class ScreeningPage:
    pairs: tuple[ScreeningPair, ...]
    next_cursor: ScreeningCursor | None


@dataclass(frozen=True)
class ResourceEstimate:
    pair_count: int
    estimated_wall_seconds: int
    estimated_cpu_hours: float
    max_concurrent_jobs: int
    cpu_per_job: int


def _valid_hash(value: str) -> bool:
    return bool(SHA256_RE.fullmatch(value or ""))


def _validate_targets(targets: Sequence[PreparedReceptorRef]) -> None:
    if not targets or len(targets) > MAX_TARGETS_PER_CAMPAIGN:
        raise ValueError(f"A campaign must include 1 to {MAX_TARGETS_PER_CAMPAIGN} reviewed targets.")
    identifiers: set[str] = set()
    for target in targets:
        if not target.target_id or target.target_id in identifiers:
            raise ValueError("Target identifiers must be nonempty and unique.")
        identifiers.add(target.target_id)
        if not target.storage_key or not _valid_hash(target.sha256):
            raise ValueError("Each target requires a managed prepared-receptor reference and SHA-256.")
        if not all((target.mechanism_reviewed, target.druggability_reviewed, target.structure_reviewed, target.researcher_approved)):
            raise ValueError("Each target requires mechanism, druggability, structure, and researcher review before screening.")


def plan_screening_page(adapter: CompoundLibraryAdapter, *, owner_id: str, targets: Sequence[PreparedReceptorRef],
                        page_size: int = 50, cursor: ScreeningCursor | None = None) -> ScreeningPage:
    """Generate a bounded target/ligand page without materializing a campaign."""
    if not owner_id:
        raise ValueError("An owner identity is required for library access.")
    if isinstance(page_size, bool) or not isinstance(page_size, int) or not 1 <= page_size <= MAX_PLANNED_PAIRS_PER_PAGE:
        raise ValueError(f"page_size must be between 1 and {MAX_PLANNED_PAIRS_PER_PAGE}.")
    _validate_targets(targets)
    position = cursor or ScreeningCursor()
    if isinstance(position.target_index, bool) or not 0 <= position.target_index <= len(targets):
        raise ValueError("Campaign cursor target index is out of range.")
    pairs: list[ScreeningPair] = []
    target_index, after_id = position.target_index, position.after_compound_id
    while target_index < len(targets) and len(pairs) < page_size:
        target = targets[target_index]
        requested = page_size - len(pairs)
        rows = list(adapter.list_prepared_page(owner_id=owner_id, after_compound_id=after_id, limit=requested))
        if len(rows) > requested:
            raise ValueError("Compound adapter returned more rows than the requested bounded page.")
        if not rows:
            target_index += 1
            after_id = None
            continue
        previous_id = after_id or ""
        for ligand in rows:
            if not ligand.compound_id or ligand.compound_id <= previous_id:
                raise ValueError("Compound adapter pages must be strictly ordered by unique compound_id.")
            if not ligand.storage_key or not _valid_hash(ligand.sha256):
                raise ValueError("Each prepared ligand requires a managed storage reference and SHA-256.")
            key = hashlib.sha256(f"{owner_id}\0{target.target_id}\0{target.sha256.lower()}\0{ligand.compound_id}\0{ligand.sha256.lower()}".encode()).hexdigest()
            pairs.append(ScreeningPair(target.target_id, ligand.compound_id, target.storage_key, target.sha256.lower(),
                                       ligand.storage_key, ligand.sha256.lower(), key))
            previous_id = ligand.compound_id
        after_id = previous_id
        if len(pairs) == page_size:
            break
        if len(rows) < requested:
            target_index += 1
            after_id = None
    next_cursor = ScreeningCursor(target_index, after_id) if target_index < len(targets) else None
    return ScreeningPage(tuple(pairs), next_cursor)


def estimate_screening_resources(*, compound_count: int, target_count: int, seconds_per_pair: int,
                                  max_concurrent_jobs: int, cpu_per_job: int, max_wall_seconds: int,
                                  max_cpu_hours: float) -> ResourceEstimate:
    values = (compound_count, target_count, seconds_per_pair, max_concurrent_jobs, cpu_per_job, max_wall_seconds)
    if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in values):
        raise ValueError("Campaign sizes, runtimes, concurrency, CPU, and budgets must be positive integers.")
    if target_count > MAX_TARGETS_PER_CAMPAIGN or max_concurrent_jobs > 64 or cpu_per_job > 256:
        raise ValueError("Campaign target count or worker allocation exceeds the configured limits.")
    if not math.isfinite(max_cpu_hours) or max_cpu_hours <= 0:
        raise ValueError("max_cpu_hours must be finite and positive.")
    pairs = compound_count * target_count
    wall_seconds = math.ceil(pairs * seconds_per_pair / max_concurrent_jobs)
    cpu_hours = pairs * seconds_per_pair * cpu_per_job / 3600
    if wall_seconds > max_wall_seconds or cpu_hours > max_cpu_hours:
        raise ValueError("Estimated campaign exceeds the researcher-approved compute budget.")
    return ResourceEstimate(pairs, wall_seconds, round(cpu_hours, 6), max_concurrent_jobs, cpu_per_job)


def estimate_campaign_resources(*, compound_count: int, seconds_per_pair: int, max_concurrent_jobs: int,
                                 cpu_per_job: int, max_wall_seconds: int, max_cpu_hours: float) -> dict:
    return asdict(estimate_screening_resources(compound_count=compound_count, target_count=1,
        seconds_per_pair=seconds_per_pair, max_concurrent_jobs=max_concurrent_jobs, cpu_per_job=cpu_per_job,
        max_wall_seconds=max_wall_seconds, max_cpu_hours=max_cpu_hours))


def aggregate_screening_progress(statuses: Sequence[str], *, planned_pairs: int) -> dict[str, int | float | str]:
    if isinstance(planned_pairs, bool) or not isinstance(planned_pairs, int) or planned_pairs < len(statuses):
        raise ValueError("planned_pairs must be at least the number of observed pair states.")
    allowed = {"queued", "running", "completed", "failed", "canceled"}
    counts = {state: 0 for state in allowed}
    for state in statuses:
        if state not in allowed:
            raise ValueError(f"Unsupported screening pair status: {state}")
        counts[state] += 1
    observed = len(statuses)
    counts.update(not_generated=planned_pairs-observed, planned_pairs=planned_pairs, observed_pairs=observed,
                  progress_percent=round(100*counts["completed"]/planned_pairs, 2) if planned_pairs else 0.0)
    terminal = observed == planned_pairs and counts["queued"] == 0 and counts["running"] == 0
    counts["campaign_state"] = "planned" if not observed else ("running" if not terminal else
        ("completed_with_failures" if counts["failed"] or counts["canceled"] else "completed"))
    return counts


_WORKER_ID = f"{socket.gethostname()}:{uuid.uuid4()}"
_LEASE_SECONDS = 60
_TERMINAL_JOB = {JobStatus.completed: "completed", JobStatus.failed: "failed", JobStatus.canceled: "canceled"}


def _safe_managed_file(raw: str, storage: Path) -> Path:
    if not raw:
        raise ValueError("The reviewed receptor input is missing.")
    resolved = Path(raw).resolve()
    root = storage.resolve()
    if root not in resolved.parents or not resolved.is_file():
        raise ValueError("The receptor file is unavailable inside managed storage.")
    return resolved


def claim_campaign(db: Session, campaign_id: str, *, worker_id: str = _WORKER_ID) -> bool:
    now = datetime.now(timezone.utc)
    claimed = db.execute(
        update(ScreeningCampaign)
        .where(
            ScreeningCampaign.id == campaign_id,
            ScreeningCampaign.status.in_(["queued", "running"]),
            (ScreeningCampaign.lease_expires_at.is_(None))
            | (ScreeningCampaign.lease_expires_at < now)
            | (ScreeningCampaign.worker_id == worker_id),
        )
        .values(worker_id=worker_id, lease_expires_at=now + timedelta(seconds=_LEASE_SECONDS), updated_at=now)
    )
    db.commit()
    return claimed.rowcount == 1


def _sync_items(db: Session, campaign: ScreeningCampaign) -> None:
    items = db.execute(select(ScreeningCampaignItem).where(ScreeningCampaignItem.campaign_id == campaign.id)).scalars().all()
    for item in items:
        if not item.job_id:
            continue
        job = db.get(DockingJob, item.job_id)
        if job is None:
            item.status = "failed"
            item.error_message = "Linked docking job is missing."
            continue
        if job.status == JobStatus.running:
            item.status = "running"
        elif job.status in _TERMINAL_JOB:
            item.status = _TERMINAL_JOB[job.status]
            item.error_message = job.error_message or ""
            if job.status == JobStatus.completed:
                result = dict(job.result_json or {})
                item.result_json = {
                    "best_affinity_kcal_mol": result.get("best_affinity_kcal_mol"),
                    "modes": result.get("modes", []),
                    "interaction_analysis": result.get("interaction_analysis", {}),
                    "warnings": result.get("warnings", []),
                    "engine": result.get("engine", ""),
                    "provenance": result.get("provenance", {}),
                }
        else:
            item.status = "queued"
        item.updated_at = datetime.now(timezone.utc)


def _dispatch_one(db: Session, campaign: ScreeningCampaign, item: ScreeningCampaignItem, *, settings) -> None:
    source_job = db.get(DockingJob, campaign.source_job_id)
    compound = db.execute(
        select(CompoundRecord).where(CompoundRecord.id == item.compound_id, CompoundRecord.user_id == campaign.user_id)
    ).scalar_one_or_none()
    if source_job is None or source_job.user_id != campaign.user_id or compound is None:
        item.status = "failed"
        item.error_message = "Campaign input ownership or source record could not be revalidated."
        return
    source_payload = dict(source_job.input_json or {})
    source_result = dict(source_job.result_json or {})
    try:
        # Reuse the exact prepared receptor that produced the reviewed source
        # result. Falling back to the submitted file preserves older jobs that
        # predate prepared-receptor provenance; the ordinary docking pipeline
        # still validates and prepares that input before execution.
        receptor_source = _safe_managed_file(
            source_result.get("receptor_path") or source_payload.get("protein_path", ""),
            Path(settings.storage_dir),
        )
        expected_prepared_hash = (
            ((source_result.get("preparation") or {}).get("receptor") or {}).get("prepared_sha256")
        )
        if expected_prepared_hash and hashlib.sha256(receptor_source.read_bytes()).hexdigest() != expected_prepared_hash:
            raise ValueError("The reviewed prepared receptor no longer matches its recorded SHA-256.")
    except (OSError, ValueError) as exc:
        item.status = "failed"
        item.error_message = str(exc)
        return
    job_id = str(uuid.uuid4())
    work_dir = Path(settings.storage_dir) / "jobs" / job_id
    inputs = work_dir / "inputs"
    try:
        inputs.mkdir(parents=True, exist_ok=False)
        receptor_target = inputs / f"receptor{receptor_source.suffix.lower()}"
        ligand_target = inputs / "ligand.smi"
        shutil.copyfile(receptor_source, receptor_target)
        ligand_target.write_text(f"{compound.canonical_smiles}\n", encoding="utf-8")
        payload = {
            "protein_path": str(receptor_target),
            "protein_sha256": hashlib.sha256(receptor_target.read_bytes()).hexdigest(),
            "ligand_path": str(ligand_target),
            "ligand_sha256": hashlib.sha256(ligand_target.read_bytes()).hexdigest(),
            "box": campaign.parameters_json["box"],
            "cpu": settings.max_parallel_cpu,
            "screening_campaign_id": campaign.id,
            "screening_compound_id": compound.id,
        }
        payload["seed"] = derive_vina_seed(job_id, payload)
        job = DockingJob(
            id=job_id,
            user_id=campaign.user_id,
            protein_name=source_job.protein_name,
            ligand_name=compound.name[:255],
            status=JobStatus.queued,
            input_json=payload,
            work_dir=str(work_dir),
        )
        db.add(job)
        item.job_id = job_id
        item.status = "queued"
        item.attempt += 1
        item.error_message = ""
        item.updated_at = datetime.now(timezone.utc)
    except Exception:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise


def advance_campaign(db: Session, campaign_id: str, *, settings, worker_id: str = _WORKER_ID) -> None:
    if not claim_campaign(db, campaign_id, worker_id=worker_id):
        return
    campaign = db.get(ScreeningCampaign, campaign_id)
    if campaign is None:
        return
    _sync_items(db, campaign)
    now = datetime.now(timezone.utc)

    if campaign.cancellation_requested or campaign.status == "canceled":
        for item in db.execute(select(ScreeningCampaignItem).where(ScreeningCampaignItem.campaign_id == campaign.id)).scalars():
            if item.job_id:
                job = db.get(DockingJob, item.job_id)
                if job and job.status == JobStatus.queued:
                    db.execute(update(DockingJob).where(DockingJob.id == job.id, DockingJob.status == JobStatus.queued).values(
                        status=JobStatus.canceled, completed_at=now, updated_at=now,
                    ))
                    item.status = "canceled"
                elif job and job.status == JobStatus.running:
                    cancel_running_process(job.id)
            elif item.status == "queued":
                item.status = "canceled"
        campaign.status = "canceled"
        campaign.completed_at = now
        campaign.lease_expires_at = None
        db.commit()
        return

    if campaign.status == "paused":
        campaign.lease_expires_at = None
        campaign.worker_id = ""
        db.commit()
        return

    items = db.execute(select(ScreeningCampaignItem).where(ScreeningCampaignItem.campaign_id == campaign.id)).scalars().all()
    active = [item for item in items if item.status in {"queued", "running"}]
    limit = min(int(campaign.parameters_json.get("max_concurrent_jobs", 1)), int(settings.max_concurrent_docking_jobs))
    capacity = max(0, limit - len(active))
    pending = [item for item in items if item.status == "queued" and item.job_id is None]
    dispatch: list[ScreeningCampaignItem] = pending[:capacity]

    compounds = campaign.compound_ids_json
    while capacity > len(dispatch) and campaign.execution_cursor < len(compounds):
        compound_id = compounds[campaign.execution_cursor]
        campaign.execution_cursor += 1
        item = ScreeningCampaignItem(campaign_id=campaign.id, compound_id=compound_id, status="queued")
        db.add(item)
        db.flush()
        dispatch.append(item)

    if dispatch:
        user = db.get(User, campaign.user_id)
        try:
            ensure_can_start_jobs(db, user, requested_jobs=len(dispatch))
            for item in dispatch:
                _dispatch_one(db, campaign, item, settings=settings)
            if campaign.started_at is None:
                campaign.started_at = now
            campaign.status = "running"
        except Exception as exc:
            campaign.status = "failed"
            campaign.completed_at = now
            for item in dispatch:
                if item.status == "queued" and item.job_id is None:
                    item.status = "failed"
                    item.error_message = "Campaign dispatch stopped by quota or resource policy."
            db.rollback()
            campaign = db.get(ScreeningCampaign, campaign_id)
            if campaign:
                campaign.status = "failed"
                campaign.completed_at = now
                campaign.resource_approval_json = {**campaign.resource_approval_json, "dispatch_failure": str(exc)[:300]}
                db.commit()
            return

    db.flush()
    all_items = db.execute(select(ScreeningCampaignItem).where(ScreeningCampaignItem.campaign_id == campaign.id)).scalars().all()
    all_generated = campaign.execution_cursor >= len(compounds)
    all_terminal = all(item.status in {"completed", "failed", "canceled"} for item in all_items)
    if all_generated and all_terminal and len(all_items) == len(compounds):
        campaign.status = "completed_with_failures" if any(item.status != "completed" for item in all_items) else "completed"
        campaign.completed_at = now
    else:
        campaign.status = "running" if campaign.started_at else "queued"
    campaign.lease_expires_at = None
    campaign.worker_id = ""
    campaign.updated_at = now
    db.commit()


def advance_screening_campaigns_once(*, max_campaigns: int = 20) -> None:
    """Recover and advance durable campaigns; docking itself remains in its existing worker."""
    from app.config import get_settings

    settings = get_settings()
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        ids = db.execute(
            select(ScreeningCampaign.id)
            .where(ScreeningCampaign.status.in_(["queued", "running", "paused", "canceled"]))
            .order_by(ScreeningCampaign.updated_at)
            .limit(max(1, max_campaigns))
        ).scalars().all()
        for campaign_id in ids:
            try:
                advance_campaign(db, campaign_id, settings=settings)
            except Exception:
                db.rollback()
                campaign = db.get(ScreeningCampaign, campaign_id)
                if campaign and campaign.status in {"queued", "running"}:
                    campaign.lease_expires_at = now
                    db.commit()
    finally:
        db.close()


def rank_campaign_candidates(items: list[ScreeningCampaignItem]) -> list[dict]:
    """Rank only completed same-target docking scores; never report success probability."""
    ranked = []
    for item in items:
        affinity = (item.result_json or {}).get("best_affinity_kcal_mol")
        if item.status != "completed" or isinstance(affinity, bool) or not isinstance(affinity, (int, float)) or not math.isfinite(affinity):
            continue
        ranked.append({"compound_id": item.compound_id, "job_id": item.job_id, "affinity_kcal_mol": float(affinity), "item_id": item.id})
    ranked.sort(key=lambda row: (row["affinity_kcal_mol"], row["compound_id"]))
    for position, row in enumerate(ranked, 1):
        row["rank"] = position
        row["rationale"] = "Ordered by docking affinity within this single campaign target; this is hypothesis-generating and not a probability of therapeutic success."
    return ranked
