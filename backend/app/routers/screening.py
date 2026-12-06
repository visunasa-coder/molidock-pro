"""Persistent, owner-scoped virtual screening campaigns."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import get_current_user
from app.models import CompoundRecord, DockingJob, JobStatus, ScreeningCampaign, ScreeningCampaignItem, User
from app.schemas import BoxParams
from app.schemas_screening import ScreeningCampaignApproval, ScreeningCampaignCreate, ScreeningCampaignOut
from app.services.screening_campaigns import rank_campaign_candidates
from app.services.screening_campaigns import estimate_campaign_resources
from app.services.subscriptions import check_can_start_jobs


router = APIRouter(prefix="/screening/campaigns", tags=["virtual screening"])


def _owned_campaign(db: Session, campaign_id: str, user: User) -> ScreeningCampaign:
    campaign = db.get(ScreeningCampaign, campaign_id)
    if campaign is None or campaign.user_id != user.id:
        raise HTTPException(status_code=404, detail="Screening campaign not found")
    return campaign


def _campaign_detail(db: Session, campaign: ScreeningCampaign) -> dict:
    items = db.execute(select(ScreeningCampaignItem).where(ScreeningCampaignItem.campaign_id == campaign.id)).scalars().all()
    compound_ids = {item.compound_id for item in items}
    compounds = db.execute(select(CompoundRecord).where(CompoundRecord.user_id == campaign.user_id,
                                                        CompoundRecord.id.in_(compound_ids))).scalars().all() if compound_ids else []
    names = {compound.id: compound.name for compound in compounds}
    counts = {state: sum(item.status == state for item in items) for state in ("queued", "running", "completed", "failed", "canceled")}
    ranked = rank_campaign_candidates(items)
    return {
        **ScreeningCampaignOut.model_validate(campaign).model_dump(mode="json"),
        "progress": {
            **counts,
            "planned_pairs": len(campaign.compound_ids_json),
            "generated_pairs": len(items),
            "progress_percent": round(100 * (counts["completed"] + counts["failed"] + counts["canceled"]) / len(campaign.compound_ids_json), 2) if campaign.compound_ids_json else 0,
        },
        "candidate_ranking": ranked,
        "items": [{"id": item.id, "compound_id": item.compound_id, "compound_name": names.get(item.compound_id, ""),
                   "job_id": item.job_id, "status": item.status, "attempt": item.attempt,
                   "error": item.error_message, "result": item.result_json} for item in items],
    }


@router.post("", response_model=ScreeningCampaignOut, status_code=status.HTTP_201_CREATED)
def create_campaign(payload: ScreeningCampaignCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> ScreeningCampaignOut:
    if len(set(payload.compound_ids)) != len(payload.compound_ids):
        raise HTTPException(status_code=422, detail="Campaign compound identifiers must be unique.")
    source = db.get(DockingJob, payload.source_job_id)
    if source is None or source.user_id != user.id:
        raise HTTPException(status_code=404, detail="Reviewed receptor docking job not found")
    if source.status != JobStatus.completed:
        raise HTTPException(status_code=409, detail="Select an owned completed docking job with prepared receptor inputs.")
    records = db.execute(select(CompoundRecord).where(CompoundRecord.user_id == user.id, CompoundRecord.id.in_(payload.compound_ids))).scalars().all()
    if len(records) != len(payload.compound_ids):
        raise HTTPException(status_code=404, detail="One or more selected compounds are unavailable in your library.")
    settings = get_settings()
    if payload.max_concurrent_jobs > settings.max_concurrent_docking_jobs:
        raise HTTPException(status_code=422, detail=f"Requested concurrency exceeds the configured local limit ({settings.max_concurrent_docking_jobs}).")
    try:
        box = BoxParams(**(payload.parameters.get("box") or (source.input_json or {}).get("box", {})))
        estimate = estimate_campaign_resources(
            compound_count=len(records), seconds_per_pair=payload.seconds_per_pair_estimate,
            max_concurrent_jobs=payload.max_concurrent_jobs, cpu_per_job=settings.max_parallel_cpu,
            max_wall_seconds=payload.max_wall_seconds, max_cpu_hours=payload.max_cpu_hours,
        )
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    campaign = ScreeningCampaign(
        user_id=user.id,
        title=payload.title.strip(),
        status="awaiting_approval",
        source_job_id=source.id,
        target_review_json={"target_id": payload.target_id.strip(), "mechanism_review": payload.mechanism_review.strip(),
                            "therapeutic_direction": payload.therapeutic_direction.strip(), "druggability_review": payload.druggability_review.strip(),
                            "structure_review": payload.structure_review.strip(), "reviewed_by": user.id,
                            "source_receptor_job_id": source.id},
        compound_ids_json=payload.compound_ids,
        parameters_json={"box": box.model_dump(), "max_concurrent_jobs": payload.max_concurrent_jobs,
                         "seconds_per_pair_estimate": payload.seconds_per_pair_estimate,
                         "estimation_note": "Duration is an explicit researcher-supplied planning estimate, not measured throughput."},
        resource_estimate_json=estimate,
    )
    db.add(campaign)
    db.commit()
    db.refresh(campaign)
    return ScreeningCampaignOut.model_validate(campaign)


@router.get("", response_model=list[ScreeningCampaignOut])
def list_campaigns(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[ScreeningCampaignOut]:
    rows = db.execute(select(ScreeningCampaign).where(ScreeningCampaign.user_id == user.id).order_by(desc(ScreeningCampaign.updated_at)).limit(100)).scalars().all()
    return [ScreeningCampaignOut.model_validate(row) for row in rows]


@router.get("/{campaign_id}")
def get_campaign(campaign_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    return _campaign_detail(db, _owned_campaign(db, campaign_id, user))


@router.post("/{campaign_id}/approval", response_model=ScreeningCampaignOut)
def approve_campaign(campaign_id: str, payload: ScreeningCampaignApproval, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> ScreeningCampaignOut:
    campaign = _owned_campaign(db, campaign_id, user)
    if campaign.status != "awaiting_approval":
        raise HTTPException(status_code=409, detail="Only campaigns awaiting approval can be approved.")
    if not payload.approved or not payload.acknowledge_computational_evidence:
        raise HTTPException(status_code=422, detail="Approval must acknowledge the planned resource use and computational evidence limitations.")
    try:
        check_can_start_jobs(db, user, requested_jobs=len(campaign.compound_ids_json))
    except HTTPException:
        raise
    campaign.resource_approval_json = {"approved": True, "acknowledge_computational_evidence": True, "approved_by": user.id}
    campaign.approved_at = datetime.now(timezone.utc)
    campaign.status = "queued"
    campaign.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(campaign)
    return ScreeningCampaignOut.model_validate(campaign)


@router.post("/{campaign_id}/pause", response_model=ScreeningCampaignOut)
def pause_campaign(campaign_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> ScreeningCampaignOut:
    campaign = _owned_campaign(db, campaign_id, user)
    if campaign.status not in {"queued", "running"}:
        raise HTTPException(status_code=409, detail="Only queued or running campaigns can be paused.")
    campaign.status = "paused"
    campaign.lease_expires_at = None
    campaign.worker_id = ""
    campaign.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(campaign)
    return ScreeningCampaignOut.model_validate(campaign)


@router.post("/{campaign_id}/resume", response_model=ScreeningCampaignOut)
def resume_campaign(campaign_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> ScreeningCampaignOut:
    campaign = _owned_campaign(db, campaign_id, user)
    if campaign.status != "paused":
        raise HTTPException(status_code=409, detail="Only paused campaigns can be resumed.")
    campaign.status = "running" if campaign.started_at else "queued"
    campaign.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(campaign)
    return ScreeningCampaignOut.model_validate(campaign)


@router.post("/{campaign_id}/cancel", response_model=ScreeningCampaignOut)
def cancel_campaign(campaign_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> ScreeningCampaignOut:
    campaign = _owned_campaign(db, campaign_id, user)
    if campaign.status in {"completed", "completed_with_failures", "failed", "canceled"}:
        raise HTTPException(status_code=409, detail="Campaign is already terminal.")
    if campaign.status == "awaiting_approval":
        campaign.status = "canceled"
        campaign.completed_at = datetime.now(timezone.utc)
    else:
        campaign.cancellation_requested = True
        campaign.status = "running"
    campaign.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(campaign)
    return ScreeningCampaignOut.model_validate(campaign)


@router.post("/{campaign_id}/items/{item_id}/retry")
def retry_campaign_item(campaign_id: str, item_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    campaign = _owned_campaign(db, campaign_id, user)
    if campaign.status not in {"completed_with_failures", "failed", "running", "paused"}:
        raise HTTPException(status_code=409, detail="Campaign cannot retry an item in its current state.")
    item = db.execute(select(ScreeningCampaignItem).where(ScreeningCampaignItem.id == item_id, ScreeningCampaignItem.campaign_id == campaign.id)).scalar_one_or_none()
    if item is None or item.status != "failed":
        raise HTTPException(status_code=404, detail="Failed campaign item not found")
    item.job_id = None
    item.status = "queued"
    item.error_message = ""
    was_paused = campaign.status == "paused"
    campaign.status = "paused" if was_paused else ("running" if campaign.started_at else "queued")
    campaign.completed_at = None
    campaign.cancellation_requested = False
    campaign.updated_at = datetime.now(timezone.utc)
    db.commit()
    return {"campaign_id": campaign.id, "item_id": item.id, "status": item.status, "attempts": item.attempt}
