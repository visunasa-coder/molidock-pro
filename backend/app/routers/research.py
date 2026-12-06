from datetime import datetime, timezone
import hashlib
import html
import json
import math
import re
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import case, desc, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import get_current_user
from app.models import CandidateAnalysisRun, CompoundRecord, DiscoveryCandidateReview, DockingJob, PhytochemicalActivity, PhytochemicalOccurrence, PhytochemicalRecord, Plan, RDPLMIRecord, ResearchAIRequest, ResearchEvidence, ResearchExperimentPlan, ResearchHypothesis, ResearchMessage, ResearchReport, ResearchSearch, ResearchSession, ResearchUsageQuota, ScientificExecutionJob, User, VaccineProject
from app.schemas_research import (
    DOIResolveRequest,
    LiteratureSearchRequest,
    ResearchAIRequestOut,
    ResearchConsentUpdate,
    ResearchEvidenceOut,
    ResearchEvidenceVersionOut,
    ResearchExperimentPlanCreate,
    ResearchExperimentPlanDecision,
    ResearchExperimentPlanOut,
    ResearchMessageCreate,
    ResearchMessageFeedback,
    ResearchMessageOut,
    ResearchHypothesisCreate,
    ResearchHypothesisDecision,
    ResearchHypothesisOut,
    ResearchReportApproval,
    ResearchReportCreate,
    ResearchReportOut,
    ResearchReportRevisionCreate,
    ResearchSessionCreate,
    ResearchSessionOut,
)
from app.services.literature import build_pubmed_query, search_pubmed
from app.services.crossref import resolve_doi
from app.services.admet import predict_admet
from app.services.research_docx import build_research_report_docx
from app.services.research_assistant import (
    PROMPT_VERSION,
    ResearchProviderError,
    ResearchProviderUnavailable,
    consent_scope,
    generate_answer,
    provider_status,
)
from app.services.ai_costs import estimate_request_cost


router = APIRouter(prefix="/research", tags=["AI Research Workspace"])
rdplmi_compat_router = APIRouter(prefix="/research", tags=["RDPLMI compatibility"])
MAX_EVIDENCE_RETRIEVAL_VERSIONS = 10


class WorkspaceResultTransferIn(BaseModel):
    source_workspace: Literal["docking", "discovery", "modelling"]
    source_module: str = Field(min_length=1, max_length=80)
    result_type: Literal["docking_job", "candidate_review", "candidate_analysis", "scientific_job"]
    result_id: str = Field(min_length=1, max_length=64)
    target_workspace: Literal["docking", "bioinformatics", "discovery", "modelling", "vaccine", "rdplmi"]
    target_module: str = Field(min_length=1, max_length=80)


def _transfer_snapshot(db: Session, user: User, payload: WorkspaceResultTransferIn) -> dict:
    if not get_settings().release_rdplmi_enabled and (payload.source_workspace == "rdplmi" or payload.target_workspace == "rdplmi"):
        raise HTTPException(status_code=404, detail="The requested research transfer is unavailable.")
    if payload.result_type == "docking_job":
        if (payload.source_workspace, payload.source_module) != ("docking", "docking"):
            raise HTTPException(status_code=422, detail="Docking job references must originate from the Molecular Docking workspace.")
        row = db.get(DockingJob, payload.result_id)
        if row is None or row.user_id != user.id:
            raise HTTPException(status_code=404, detail="Scientific result not found.")
        job_status = getattr(row.status, "value", row.status)
        if job_status != "completed":
            raise HTTPException(status_code=409, detail="Only completed docking jobs can be transferred as results.")
        if (payload.target_workspace, payload.target_module) not in {("discovery", "hits"), ("rdplmi", "rdplmi")}:
            raise HTTPException(status_code=422, detail="Completed docking results can be handed to Hit Identification or RDPLMI.")
        result = row.result_json if isinstance(row.result_json, dict) else {}
        snapshot = {"id": row.id, "status": job_status, "protein_name": row.protein_name, "ligand_name": row.ligand_name,
                    "result_summary": {key: result[key] for key in ("best_affinity_kcal_mol", "pose_count", "engine", "engine_version") if key in result},
                    "completed_at": row.completed_at.isoformat() if row.completed_at else None}
    elif payload.result_type == "candidate_review":
        row = db.get(DiscoveryCandidateReview, payload.result_id)
        if row is None or row.user_id != user.id:
            raise HTTPException(status_code=404, detail="Scientific result not found.")
        stage_module = {"hit": "hits", "lead": "leads", "optimization": "optimization"}[row.stage]
        if payload.source_workspace != "discovery" or payload.source_module != stage_module:
            raise HTTPException(status_code=422, detail="Candidate stage does not match the declared source workspace/module.")
        transitions = {"hit": "leads", "lead": "optimization", "optimization": None}
        allowed = {("rdplmi", "rdplmi")}
        next_module = transitions[row.stage]
        if next_module:
            allowed.add(("discovery", next_module))
        if (payload.target_workspace, payload.target_module) not in allowed:
            raise HTTPException(status_code=422, detail="Candidate stage is not compatible with the selected destination.")
        if payload.target_workspace == "discovery" and row.decision != "accepted":
            raise HTTPException(status_code=409, detail=f"Accept the {row.stage} review before transferring it to the next discovery stage.")
        provenance = row.provenance_json if isinstance(row.provenance_json, dict) else {}
        snapshot = {"id": row.id, "stage": row.stage, "decision": row.decision, "evidence_class": row.evidence_class,
                    "evidence_reference": row.evidence_reference, "structure_name": row.structure_name,
                    "structure_format": row.structure_format, "structure_input": row.structure_input,
                    "structure_validation_status": row.structure_validation_status,
                    "structure_sha256": provenance.get("structure_sha256"), "created_at": row.created_at.isoformat()}
    elif payload.result_type == "candidate_analysis":
        row = db.get(CandidateAnalysisRun, payload.result_id)
        if row is None or row.user_id != user.id:
            raise HTTPException(status_code=404, detail="Scientific result not found.")
        stage_module = {"hit": "hits", "lead": "leads", "optimization": "optimization"}[row.stage]
        if payload.source_workspace != "discovery" or payload.source_module != stage_module:
            raise HTTPException(status_code=422, detail="Analysis stage does not match the declared source workspace/module.")
        if (payload.target_workspace, payload.target_module) not in {("discovery", stage_module), ("rdplmi", "rdplmi")}:
            raise HTTPException(status_code=422, detail="Assay analysis is compatible with its matching discovery stage or RDPLMI evidence review.")
        snapshot = {"id": row.id, "stage": row.stage, "title": row.title, "result": row.result_json,
                    "created_at": row.created_at.isoformat()}
    else:
        if payload.source_workspace != "modelling":
            raise HTTPException(status_code=422, detail="Scientific execution jobs must originate from Molecular Modelling.")
        row = db.get(ScientificExecutionJob, payload.result_id)
        if row is None or row.owner_id != user.id:
            raise HTTPException(status_code=404, detail="Scientific result not found.")
        if row.status != "completed":
            raise HTTPException(status_code=409, detail="Only completed scientific execution jobs can be transferred.")
        compatible = {"mm_minimize": {("modelling", "design"), ("rdplmi", "rdplmi")},
                      "qsar_fit": {("discovery", "qsar"), ("rdplmi", "rdplmi")}}
        if payload.source_module != row.operation or (payload.target_workspace, payload.target_module) not in compatible.get(row.operation, set()):
            raise HTTPException(status_code=422, detail="Scientific job operation is incompatible with the selected destination.")
        result = row.result_json if isinstance(row.result_json, dict) else {}
        snapshot = {"id": row.id, "operation": row.operation, "status": row.status, "result_summary": result,
                    "completed_at": row.completed_at.isoformat() if row.completed_at else None}
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {"snapshot": snapshot, "sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest()}


def _markdown_escape(value: str) -> str:
    safe = html.escape(str(value).replace("\r", " "), quote=False)
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|>])", r"\\\1", safe)


def _owned_session(db: Session, user: User, session_id: str) -> ResearchSession:
    row = db.execute(
        select(ResearchSession).where(ResearchSession.id == session_id, ResearchSession.user_id == user.id)
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Research session not found")
    return row


def _metadata_with_previous_retrieval(evidence: ResearchEvidence, new_metadata: object) -> dict:
    metadata = dict(new_metadata) if isinstance(new_metadata, dict) else {}
    previous_metadata = evidence.metadata_json if isinstance(evidence.metadata_json, dict) else {}
    previous_versions = previous_metadata.get("molidock_retrieval_history")
    versions = (
        [item for item in previous_versions if isinstance(item, dict)][-MAX_EVIDENCE_RETRIEVAL_VERSIONS:]
        if isinstance(previous_versions, list) else []
    )
    previous_retrieval = evidence.retrieved_at
    if previous_retrieval is not None and previous_retrieval.tzinfo is None:
        previous_retrieval = previous_retrieval.replace(tzinfo=timezone.utc)
    snapshot = {
        "retrieved_at": previous_retrieval.isoformat() if previous_retrieval else None,
        "title": evidence.title[:1000],
        "url": evidence.url[:2048],
        "year": evidence.year,
        "snippet": evidence.snippet[:8000],
    }
    previous_source_metadata = previous_metadata
    citation_metadata = {}
    for key in ("authors", "journal", "publisher", "publication_date"):
        value = previous_source_metadata.get(key)
        if key == "authors" and isinstance(value, list):
            citation_metadata[key] = [item[:200] for item in value[:30] if isinstance(item, str)][:30]
        elif isinstance(value, str):
            citation_metadata[key] = value[:1000 if key == "publication_date" else 300]
    if citation_metadata:
        snapshot["citation_metadata"] = citation_metadata
    digest_input = json.dumps(
        {key: snapshot[key] for key in ("title", "url", "year", "snippet", "citation_metadata") if key in snapshot},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    snapshot["content_sha256"] = hashlib.sha256(digest_input).hexdigest()
    metadata["molidock_retrieval_history"] = (versions + [snapshot])[-MAX_EVIDENCE_RETRIEVAL_VERSIONS:]
    return metadata


def _monthly_limit(user: User, settings) -> int:
    return {
        Plan.free: settings.ai_max_monthly_requests_free,
        Plan.pro: settings.ai_max_monthly_requests_pro,
        Plan.lab: settings.ai_max_monthly_requests_lab,
        Plan.enterprise: settings.ai_max_monthly_requests_lab,
    }.get(user.plan, 0)


def _reserve_monthly_request(db: Session, user: User, settings) -> None:
    limit = _monthly_limit(user, settings)
    if limit <= 0:
        raise HTTPException(status_code=429, detail="Monthly research assistant request limit reached.")
    period = datetime.now(timezone.utc).date().replace(day=1)
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        insert = pg_insert(ResearchUsageQuota)
    elif dialect == "sqlite":
        insert = sqlite_insert(ResearchUsageQuota)
    else:
        raise HTTPException(status_code=503, detail="Research quota storage is unavailable.")
    statement = insert.values(user_id=user.id, period_start=period, request_count=1).on_conflict_do_update(
        index_elements=[ResearchUsageQuota.user_id, ResearchUsageQuota.period_start],
        set_={"request_count": ResearchUsageQuota.request_count + 1},
        where=ResearchUsageQuota.request_count < limit,
    ).returning(ResearchUsageQuota.request_count)
    try:
        reserved = db.execute(statement).scalar_one_or_none()
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(status_code=503, detail="Research quota storage is unavailable.") from None
    if reserved is None:
        raise HTTPException(status_code=429, detail="Monthly research assistant request limit reached.")


@router.get("/provider-status")
def research_provider_status(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    state = provider_status(get_settings())
    period = datetime.now(timezone.utc).date().replace(day=1)
    used = db.execute(select(ResearchUsageQuota.request_count).where(
        ResearchUsageQuota.user_id == user.id, ResearchUsageQuota.period_start == period,
    )).scalar_one_or_none() or 0
    return {
        **state,
        "external_data_consent_required": state["external"],
        "monthly_request_limit": _monthly_limit(user, get_settings()),
        "monthly_requests_used": used,
    }


@router.get("/sessions", response_model=list[ResearchSessionOut])
def list_sessions(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return db.execute(
        select(ResearchSession).where(ResearchSession.user_id == user.id)
        .order_by(desc(ResearchSession.updated_at), desc(ResearchSession.id)).limit(100)
    ).scalars().all()


@router.post("/sessions", response_model=ResearchSessionOut, status_code=status.HTTP_201_CREATED)
def create_session(payload: ResearchSessionCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = ResearchSession(user_id=user.id, title=payload.title.strip() or "Research conversation")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.post("/sessions/{session_id}/transfers", status_code=status.HTTP_201_CREATED)
def create_workspace_result_transfer(
    session_id: str, payload: WorkspaceResultTransferIn,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
) -> dict:
    """Persist an owner-scoped reference handoff without copying the scientific result."""
    session = _owned_session(db, user, session_id)
    verified = _transfer_snapshot(db, user, payload)
    transfer_key = f"transfer:{payload.result_type}:{payload.result_id}:{payload.target_workspace}:{payload.target_module}"
    existing = db.execute(select(ResearchEvidence).where(
        ResearchEvidence.session_id == session.id,
        ResearchEvidence.user_id == user.id,
        ResearchEvidence.source == "MoliDockPro",
        ResearchEvidence.source_identifier == transfer_key,
    )).scalar_one_or_none()
    if existing is not None:
        return {"transfer_id": existing.id, "created": False,
                "evidence": ResearchEvidenceOut.model_validate(existing).model_dump(mode="json"),
                "metadata": existing.metadata_json}
    transfer_id = str(uuid.uuid4())
    metadata = {
        "record_type": "workspace_result_transfer",
        "source_workspace": payload.source_workspace,
        "source_module": payload.source_module,
        "result_type": payload.result_type,
        "result_id": payload.result_id,
        "target_workspace": payload.target_workspace,
        "target_module": payload.target_module,
        "source_sha256": verified["sha256"],
        "transfer_id": transfer_id,
        "owner_id": user.id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "artifact_policy": "owner-scoped reference; source scientific result remains canonical and no file is copied",
        "scientific_limitations": ["A handoff does not itself validate scientific conclusions or complete the target workflow."],
    }
    route = f"/workspace/{payload.target_workspace}/{payload.target_module}?research_session_id={session.id}&transfer_id={transfer_id}"
    evidence = ResearchEvidence(
        id=transfer_id,
        session_id=session.id,
        user_id=user.id,
        source="MoliDockPro",
        source_identifier=transfer_key,
        title=f"{payload.result_type.replace('_', ' ').title()} handoff to {payload.target_workspace}/{payload.target_module}",
        url=route,
        snippet=f"Owner-scoped reference from {payload.source_workspace}/{payload.source_module}; open the handoff to inspect the canonical source result.",
        metadata_json=metadata,
    )
    db.add(evidence)
    session.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(evidence)
    return {"transfer_id": evidence.id, "created": True,
            "evidence": ResearchEvidenceOut.model_validate(evidence).model_dump(mode="json"),
            "metadata": metadata}


@router.get("/sessions/{session_id}/transfers/{transfer_id}")
def resolve_workspace_result_transfer(
    session_id: str, transfer_id: str,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
) -> dict:
    session = _owned_session(db, user, session_id)
    evidence = db.execute(select(ResearchEvidence).where(
        ResearchEvidence.id == transfer_id,
        ResearchEvidence.session_id == session.id,
        ResearchEvidence.user_id == user.id,
        ResearchEvidence.source == "MoliDockPro",
    )).scalar_one_or_none()
    if evidence is None or (evidence.metadata_json or {}).get("record_type") != "workspace_result_transfer":
        raise HTTPException(status_code=404, detail="Workspace result handoff not found.")
    metadata = evidence.metadata_json
    payload = WorkspaceResultTransferIn(
        source_workspace=metadata["source_workspace"], source_module=metadata["source_module"],
        result_type=metadata["result_type"], result_id=metadata["result_id"],
        target_workspace=metadata["target_workspace"], target_module=metadata["target_module"],
    )
    verified = _transfer_snapshot(db, user, payload)
    stale = verified["sha256"] != metadata.get("source_sha256")
    return {
        "transfer_id": evidence.id,
        "target_workspace": metadata["target_workspace"],
        "target_module": metadata["target_module"],
        "source_workspace": metadata["source_workspace"],
        "source_module": metadata["source_module"],
        "result_type": metadata["result_type"],
        "result_id": metadata["result_id"],
        "source_sha256_at_transfer": metadata["source_sha256"],
        "source_sha256_current": verified["sha256"],
        "stale_source": stale,
        "result": None if stale else verified["snapshot"],
        "provenance": metadata,
    }


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_session(session_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = _owned_session(db, user, session_id)
    db.query(ResearchAIRequest).filter_by(session_id=row.id, user_id=user.id).delete(synchronize_session=False)
    db.query(ResearchExperimentPlan).filter_by(session_id=row.id, user_id=user.id).delete(synchronize_session=False)
    db.query(ResearchMessage).filter_by(session_id=row.id, user_id=user.id).delete(synchronize_session=False)
    db.query(ResearchEvidence).filter_by(session_id=row.id, user_id=user.id).delete(synchronize_session=False)
    db.query(ResearchSearch).filter_by(session_id=row.id, user_id=user.id).delete(synchronize_session=False)
    db.query(ResearchHypothesis).filter_by(session_id=row.id, user_id=user.id).delete(synchronize_session=False)
    db.query(ResearchReport).filter_by(session_id=row.id, user_id=user.id).delete(synchronize_session=False)
    db.delete(row)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/sessions/{session_id}/consent", response_model=ResearchSessionOut)
def update_external_consent(
    session_id: str, payload: ResearchConsentUpdate,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    row = _owned_session(db, user, session_id)
    state = provider_status(get_settings())
    row.external_data_consent = payload.allow_external_data
    row.external_consent_provider = consent_scope(get_settings()) if payload.allow_external_data else ""
    row.external_consent_at = datetime.now(timezone.utc) if payload.allow_external_data else None
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return row


@router.get("/sessions/{session_id}/messages", response_model=list[ResearchMessageOut])
def list_messages(session_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = _owned_session(db, user, session_id)
    return db.execute(
        select(ResearchMessage).where(ResearchMessage.session_id == row.id, ResearchMessage.user_id == user.id)
        .order_by(
            ResearchMessage.created_at,
            case((ResearchMessage.role == "user", 0), else_=1),
            ResearchMessage.id,
        ).limit(200)
    ).scalars().all()


@router.put("/sessions/{session_id}/messages/{message_id}/feedback", response_model=ResearchMessageOut)
def update_research_message_feedback(
    session_id: str, message_id: str, payload: ResearchMessageFeedback,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    message = db.execute(select(ResearchMessage).where(
        ResearchMessage.id == message_id,
        ResearchMessage.session_id == session.id,
        ResearchMessage.user_id == user.id,
        ResearchMessage.role == "assistant",
    )).scalar_one_or_none()
    if message is None:
        raise HTTPException(status_code=404, detail="Assistant response not found")
    message.feedback_rating = payload.rating
    message.feedback_comment = payload.comment or None
    message.feedback_updated_at = datetime.now(timezone.utc)
    session.updated_at = message.feedback_updated_at
    try:
        db.commit()
        db.refresh(message)
    except Exception:
        db.rollback()
        raise HTTPException(status_code=503, detail="Could not save response feedback") from None
    return message


@router.delete("/sessions/{session_id}/messages/{message_id}/feedback", status_code=status.HTTP_204_NO_CONTENT)
def delete_research_message_feedback(
    session_id: str, message_id: str,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    message = db.execute(select(ResearchMessage).where(
        ResearchMessage.id == message_id,
        ResearchMessage.session_id == session.id,
        ResearchMessage.user_id == user.id,
        ResearchMessage.role == "assistant",
    )).scalar_one_or_none()
    if message is None:
        raise HTTPException(status_code=404, detail="Assistant response not found")
    message.feedback_rating = None
    message.feedback_comment = None
    message.feedback_updated_at = None
    session.updated_at = datetime.now(timezone.utc)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(status_code=503, detail="Could not delete response feedback") from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/sessions/{session_id}/evidence", response_model=list[ResearchEvidenceOut])
def list_evidence(session_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = _owned_session(db, user, session_id)
    return db.execute(
        select(ResearchEvidence).where(ResearchEvidence.session_id == row.id, ResearchEvidence.user_id == user.id)
        .order_by(desc(ResearchEvidence.retrieved_at), desc(ResearchEvidence.id)).limit(100)
    ).scalars().all()


@router.post("/sessions/{session_id}/literature-search", response_model=list[ResearchEvidenceOut])
def literature_search(
    session_id: str, payload: LiteratureSearchRequest,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    row = _owned_session(db, user, session_id)
    if not row.external_data_consent:
        raise HTTPException(status_code=409, detail="Allow sending the search query to PubMed before searching.")
    try:
        results = search_pubmed(
            payload.query, limit=payload.limit,
            year_from=payload.year_from, year_to=payload.year_to, organism=payload.organism,
            disease=payload.disease, compound=payload.compound, target=payload.target,
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except Exception:
        raise HTTPException(status_code=502, detail="PubMed search is temporarily unavailable.") from None
    output = []
    try:
        for result in results:
            evidence = db.execute(select(ResearchEvidence).where(
                ResearchEvidence.session_id == row.id,
                ResearchEvidence.user_id == user.id,
                ResearchEvidence.source == "PubMed",
                ResearchEvidence.source_identifier == result["source_identifier"],
            )).scalar_one_or_none()
            if evidence is None:
                evidence = ResearchEvidence(
                    session_id=row.id, user_id=user.id, source="PubMed",
                    source_identifier=result["source_identifier"], title=result["title"],
                    url=result["url"], year=result["year"], snippet=result["snippet"],
                    metadata_json=result["metadata"],
                )
                db.add(evidence)
            else:
                evidence.title = result["title"]
                evidence.url = result["url"]
                evidence.year = result["year"]
                evidence.snippet = result["snippet"]
                evidence.metadata_json = _metadata_with_previous_retrieval(evidence, result["metadata"])
                evidence.retrieved_at = datetime.now(timezone.utc)
            output.append(evidence)
        row.updated_at = datetime.now(timezone.utc)
        db.add(ResearchSearch(
            session_id=row.id, user_id=user.id, source="PubMed",
            query=build_pubmed_query(
                payload.query, year_from=payload.year_from, year_to=payload.year_to, organism=payload.organism,
                disease=payload.disease, compound=payload.compound, target=payload.target,
            ),
            result_count=len(results), result_identifiers=[item["source_identifier"] for item in results],
        ))
        db.commit()
        for item in output:
            db.refresh(item)
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not save literature results.") from None
    return output


@router.post("/sessions/{session_id}/evidence/{evidence_id}/refresh", response_model=ResearchEvidenceOut)
def refresh_pubmed_evidence(
    session_id: str, evidence_id: str,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    if not session.external_data_consent:
        raise HTTPException(status_code=409, detail="Allow sending this PubMed record identifier before refreshing metadata.")
    evidence = db.execute(select(ResearchEvidence).where(
        ResearchEvidence.id == evidence_id,
        ResearchEvidence.session_id == session.id,
        ResearchEvidence.user_id == user.id,
        ResearchEvidence.source == "PubMed",
    )).scalar_one_or_none()
    if evidence is None:
        raise HTTPException(status_code=404, detail="PubMed evidence not found")
    pmid = evidence.source_identifier
    if not re.fullmatch(r"[0-9]{1,20}", pmid):
        raise HTTPException(status_code=422, detail="Saved PubMed identifier is invalid")
    try:
        results = search_pubmed(f"{pmid}[uid]", limit=1)
    except Exception:
        raise HTTPException(status_code=502, detail="PubMed metadata refresh is temporarily unavailable.") from None
    if (
        not isinstance(results, list) or len(results) != 1
        or not isinstance(results[0], dict)
        or results[0].get("source_identifier") != pmid
    ):
        raise HTTPException(status_code=502, detail="PubMed did not return the requested record; saved evidence was preserved.")
    result = results[0]
    year = result.get("year")
    if (
        not isinstance(result.get("title"), str) or not result["title"].strip() or len(result["title"]) > 1000
        or result.get("url") != f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
        or (year is not None and (isinstance(year, bool) or not isinstance(year, int) or not 1800 <= year <= 2100))
        or not isinstance(result.get("snippet"), str) or len(result["snippet"]) > 8000
        or not isinstance(result.get("metadata"), dict)
    ):
        raise HTTPException(status_code=502, detail="PubMed returned invalid record metadata; saved evidence was preserved.")
    now = datetime.now(timezone.utc)
    evidence.metadata_json = _metadata_with_previous_retrieval(evidence, result.get("metadata"))
    evidence.title = result["title"]
    evidence.url = result["url"]
    evidence.year = year
    evidence.snippet = result["snippet"]
    evidence.retrieved_at = now
    session.updated_at = now
    db.add(ResearchSearch(
        session_id=session.id, user_id=user.id, source="PubMed", query=f"{pmid}[uid]",
        result_count=1, result_identifiers=[pmid],
    ))
    try:
        db.commit()
        db.refresh(evidence)
    except Exception:
        db.rollback()
        raise HTTPException(status_code=503, detail="Could not save refreshed PubMed metadata.") from None
    return evidence


@router.get(
    "/sessions/{session_id}/evidence/{evidence_id}/history",
    response_model=list[ResearchEvidenceVersionOut],
)
def list_pubmed_evidence_history(
    session_id: str, evidence_id: str,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    evidence = db.execute(select(ResearchEvidence).where(
        ResearchEvidence.id == evidence_id,
        ResearchEvidence.session_id == session.id,
        ResearchEvidence.user_id == user.id,
        ResearchEvidence.source.in_(("PubMed", "Crossref")),
    )).scalar_one_or_none()
    if evidence is None:
        raise HTTPException(status_code=404, detail="Literature evidence not found")
    metadata = evidence.metadata_json if isinstance(evidence.metadata_json, dict) else {}
    versions = metadata.get("molidock_retrieval_history")
    if not isinstance(versions, list):
        return []
    output = []
    for item in versions[-MAX_EVIDENCE_RETRIEVAL_VERSIONS:]:
        if not isinstance(item, dict):
            continue
        try:
            output.append(ResearchEvidenceVersionOut.model_validate(item))
        except Exception:
            continue
    return output


@router.post("/sessions/{session_id}/resolve-doi", response_model=ResearchEvidenceOut, status_code=status.HTTP_201_CREATED)
def resolve_research_doi(
    session_id: str, payload: DOIResolveRequest,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    row = _owned_session(db, user, session_id)
    if not row.external_data_consent:
        raise HTTPException(status_code=409, detail="Allow sending the DOI to Crossref before resolving it.")
    try:
        result = resolve_doi(payload.doi)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except RuntimeError:
        raise HTTPException(status_code=502, detail="Crossref DOI lookup is temporarily unavailable.") from None
    evidence = db.execute(select(ResearchEvidence).where(
        ResearchEvidence.session_id == row.id, ResearchEvidence.user_id == user.id,
        ResearchEvidence.source == "Crossref", ResearchEvidence.source_identifier == result["source_identifier"],
    )).scalar_one_or_none()
    try:
        if evidence is None:
            evidence = ResearchEvidence(
                session_id=row.id, user_id=user.id, source="Crossref",
                source_identifier=result["source_identifier"], title=result["title"],
                url=result["url"], year=result["year"], snippet="",
                metadata_json=result["metadata"],
            )
            db.add(evidence)
        else:
            evidence.title = result["title"]
            evidence.url = result["url"]
            evidence.year = result["year"]
            evidence.metadata_json = result["metadata"]
            evidence.retrieved_at = datetime.now(timezone.utc)
        db.add(ResearchSearch(
            session_id=row.id, user_id=user.id, source="Crossref", query=result["source_identifier"],
            result_count=1, result_identifiers=[result["source_identifier"]],
        ))
        row.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(evidence)
        return evidence
    except Exception:
        db.rollback()
        raise HTTPException(status_code=503, detail="Could not save DOI metadata.") from None


@router.post("/sessions/{session_id}/evidence/{evidence_id}/doi-refresh", response_model=ResearchEvidenceOut)
def refresh_crossref_evidence(
    session_id: str, evidence_id: str,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    if not session.external_data_consent:
        raise HTTPException(status_code=409, detail="Allow sending this DOI to Crossref before refreshing metadata.")
    evidence = db.execute(select(ResearchEvidence).where(
        ResearchEvidence.id == evidence_id, ResearchEvidence.session_id == session.id,
        ResearchEvidence.user_id == user.id, ResearchEvidence.source == "Crossref",
    )).scalar_one_or_none()
    if evidence is None:
        raise HTTPException(status_code=404, detail="Crossref evidence not found")
    try:
        result = resolve_doi(evidence.source_identifier)
    except (ValueError, RuntimeError):
        raise HTTPException(status_code=502, detail="Crossref metadata refresh is temporarily unavailable; saved evidence was preserved.") from None
    if result.get("source_identifier", "").casefold() != evidence.source_identifier.casefold():
        raise HTTPException(status_code=502, detail="Crossref returned a different DOI; saved evidence was preserved.")
    now = datetime.now(timezone.utc)
    evidence.metadata_json = _metadata_with_previous_retrieval(evidence, result.get("metadata"))
    evidence.title = result["title"]
    evidence.url = result["url"]
    evidence.year = result["year"]
    evidence.snippet = ""
    evidence.retrieved_at = now
    session.updated_at = now
    db.add(ResearchSearch(
        session_id=session.id, user_id=user.id, source="Crossref", query=evidence.source_identifier,
        result_count=1, result_identifiers=[evidence.source_identifier],
    ))
    try:
        db.commit()
        db.refresh(evidence)
    except Exception:
        db.rollback()
        raise HTTPException(status_code=503, detail="Could not save refreshed DOI metadata.") from None
    return evidence


@router.get("/sessions/{session_id}/search-history")
def list_search_history(session_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = _owned_session(db, user, session_id)
    return db.execute(select(ResearchSearch).where(
        ResearchSearch.session_id == row.id, ResearchSearch.user_id == user.id,
    ).order_by(desc(ResearchSearch.retrieved_at)).limit(100)).scalars().all()


@rdplmi_compat_router.post("/sessions/{session_id}/attach-rdplmi/{record_id}", response_model=ResearchEvidenceOut, status_code=status.HTTP_201_CREATED)
def attach_rdplmi_record(
    session_id: str, record_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    record = db.execute(select(RDPLMIRecord).where(
        RDPLMIRecord.id == record_id, RDPLMIRecord.user_id == user.id,
    )).scalar_one_or_none()
    if record is None:
        raise HTTPException(status_code=404, detail="Research record not found")
    identifier = f"rdplmi:{record.id}"
    existing = db.execute(select(ResearchEvidence).where(
        ResearchEvidence.session_id == session.id,
        ResearchEvidence.source == "RDPLMI",
        ResearchEvidence.source_identifier == identifier,
        ResearchEvidence.user_id == user.id,
    )).scalar_one_or_none()
    if existing:
        return existing
    rdplmi_context = {
        "knowledge_system": record.knowledge_system,
        "disease": record.rare_disease_name,
        "disease_identifier": record.disease_identifier,
        "botanical_name": record.botanical_name,
        "plant_part": record.plant_part,
        "traditional_preparation": record.traditional_preparation,
        "knowledge_context": record.knowledge_context[:1000],
        "compound_name": record.compound_name,
        "pubchem_cid": record.pubchem_cid,
        "target_gene_symbol": record.target_gene_symbol,
        "target_uniprot_id": record.target_uniprot_id,
        "structure_pdb_id": record.structure_pdb_id,
        "evidence_type": record.evidence_type,
        "source_title": record.source_title,
        "source_accession_or_doi": record.source_accession_or_doi,
        "evidence_summary": record.evidence_summary[:1200],
        "limitations": record.limitations[:800],
        "independently_verified": False,
        "smiles_attached": False,
    }
    labels = (
        ("Knowledge system", "knowledge_system", 40), ("Disease", "disease", 160),
        ("Disease identifier", "disease_identifier", 80), ("Botanical name", "botanical_name", 120),
        ("Plant part", "plant_part", 80), ("Traditional preparation", "traditional_preparation", 120),
        ("Knowledge context", "knowledge_context", 150), ("Compound name", "compound_name", 120),
        ("PubChem CID", "pubchem_cid", 30), ("Target gene", "target_gene_symbol", 40),
        ("UniProt ID", "target_uniprot_id", 20), ("PDB ID", "structure_pdb_id", 4),
        ("Evidence type", "evidence_type", 50), ("Source title", "source_title", 180),
        ("Source accession/DOI", "source_accession_or_doi", 120),
        ("Stated limitations", "limitations", 500), ("Source summary", "evidence_summary", 400),
    )
    snippet_parts = ["Owner-provided RDPLMI research intake; claims and identifiers have not been independently verified."]
    remaining = 2400 - len(snippet_parts[0])
    for label, key, max_chars in labels:
        value = rdplmi_context.get(key)
        if value in (None, ""):
            continue
        rendered = str(value).replace("\r", " ").replace("\n", " ")
        prefix = f"\n{label}: "
        room = remaining - len(prefix)
        if room <= 0:
            break
        rendered = rendered[:min(room, max_chars)]
        snippet_parts.append(prefix + rendered)
        remaining -= len(prefix) + len(rendered)
    row = ResearchEvidence(
        session_id=session.id, user_id=user.id, source="RDPLMI", source_identifier=identifier,
        title=f"RDPLMI research intake: {record.rare_disease_name}",
        url=str(record.source_url), snippet="".join(snippet_parts), year=None,
        metadata_json=rdplmi_context,
    )
    db.add(row)
    session.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return row


def _vaccine_analysis_context(project: VaccineProject) -> dict:
    """Whitelist a bounded analysis summary; never attach raw sequences or artifact paths."""
    result = project.result_json if isinstance(project.result_json, dict) else {}
    profile = result.get("sequenceProfile") if isinstance(result.get("sequenceProfile"), dict) else {}
    provenance = result.get("analysisProvenance") if isinstance(result.get("analysisProvenance"), dict) else {}

    def finite_number(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return value if math.isfinite(value) else None

    profile_summary = {}
    for key in ("length", "molecularWeightDa", "gravy", "aromaticity", "estimatedPI", "estimatedChargePH7"):
        value = finite_number(profile.get(key))
        if value is not None:
            profile_summary[key] = value
    composition = profile.get("composition")
    if isinstance(composition, dict):
        profile_summary["composition"] = {
            key: value for key, value in list(composition.items())[:21]
            if isinstance(key, str) and re.fullmatch(r"[A-Z*]", key)
            and isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= len(project.sequence)
        }
    warnings = profile.get("warnings")
    if isinstance(warnings, list):
        profile_summary["warnings"] = [item[:250] for item in warnings[:5] if isinstance(item, str)]
    note = profile.get("methodNote")
    if isinstance(note, str):
        profile_summary["methodNote"] = note[:400]

    predictor_summary = {}
    predictors = provenance.get("predictors")
    if isinstance(predictors, dict):
        for name in ("mhcI", "mhcII", "bcell", "mhcIProcessing"):
            item = predictors.get(name)
            if not isinstance(item, dict):
                continue
            predictor = {}
            for key in ("provider", "method"):
                value = item.get(key)
                if isinstance(value, str):
                    predictor[key] = value[:120]
            alleles = item.get("alleles")
            if isinstance(alleles, list):
                predictor["alleles"] = [value[:40] for value in alleles[:12] if isinstance(value, str)]
            for key in ("peptideLength", "rankThresholdPercent"):
                value = finite_number(item.get(key))
                if value is not None:
                    predictor[key] = value
            predictor_summary[name] = predictor

    raw_candidates = result.get("candidates")
    candidates = raw_candidates if isinstance(raw_candidates, list) else []
    candidate_summary = []
    for item in candidates[:5]:
        if not isinstance(item, dict):
            continue
        candidate = {}
        for key in ("type", "allele"):
            value = item.get(key)
            if isinstance(value, str):
                candidate[key] = value[:50]
        for key in ("start", "end", "rankPercent", "bcellOverlap", "processingScore", "compositeScore"):
            value = finite_number(item.get(key))
            if value is not None:
                candidate[key] = value
        if isinstance(item.get("requiresSafetyReview"), bool):
            candidate["requiresSafetyReview"] = item["requiresSafetyReview"]
        candidate_summary.append(candidate)

    gaps = result.get("validationGaps")
    safe_gaps = [item[:250] for item in gaps[:5] if isinstance(item, str)] if isinstance(gaps, list) else []
    ranking = provenance.get("candidateRanking")
    ranking_limits = ranking.get("limitations") if isinstance(ranking, dict) else None
    sequence_hash = provenance.get("inputSequenceSha256")
    return {
        "record_type": "owner-attached vaccine sequence analysis summary",
        "project_name": project.name[:255],
        "source_accession": project.source_accession[:80],
        "project_status": project.status,
        "sequence_length": len(project.sequence),
        "sequence_sha256": sequence_hash if isinstance(sequence_hash, str) and re.fullmatch(r"[a-fA-F0-9]{64}", sequence_hash) else None,
        "analyzed_at_utc": str(provenance.get("analyzedAtUtc", ""))[:40],
        "sequence_profile": profile_summary,
        "predictors": predictor_summary,
        "candidate_count_returned": len(candidates),
        "top_candidates_without_peptide_sequences": candidate_summary,
        "candidate_ranking_limitations": ranking_limits[:500] if isinstance(ranking_limits, str) else "",
        "validation_gaps": safe_gaps,
        "scientific_limits": (
            "Sequence descriptors are computational observations; epitope predictions and ranking are in-silico hypotheses. "
            "They do not establish immunogenicity, safety, protective immunity, or clinical benefit."
        ),
    }


@router.post("/sessions/{session_id}/attach-vaccine-project/{project_id}", response_model=ResearchEvidenceOut, status_code=status.HTTP_201_CREATED)
def attach_vaccine_analysis(
    session_id: str, project_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    project = db.execute(select(VaccineProject).where(
        VaccineProject.id == project_id, VaccineProject.user_id == user.id,
    )).scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail="Vaccine project not found")
    if project.status not in {"analyzed", "construct_ready"}:
        raise HTTPException(status_code=409, detail="Complete vaccine analysis before attaching its results.")
    result = project.result_json if isinstance(project.result_json, dict) else {}
    provenance = result.get("analysisProvenance") if isinstance(result.get("analysisProvenance"), dict) else {}
    expected_hash = hashlib.sha256(project.sequence.encode("ascii")).hexdigest()
    if provenance.get("inputSequenceSha256") != expected_hash:
        raise HTTPException(status_code=409, detail="Vaccine analysis provenance does not match the saved sequence.")
    summary = _vaccine_analysis_context(project)
    snippet = json.dumps(summary, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    if len(snippet) > 7000:
        raise HTTPException(status_code=422, detail="Vaccine analysis summary exceeds the research context limit.")
    identifier = f"vaccine:{project.id}"
    row = db.execute(select(ResearchEvidence).where(
        ResearchEvidence.session_id == session.id, ResearchEvidence.user_id == user.id,
        ResearchEvidence.source == "MoliDock Pro Vaccine", ResearchEvidence.source_identifier == identifier,
    )).scalar_one_or_none()
    if row is None:
        row = ResearchEvidence(
            session_id=session.id, user_id=user.id, source="MoliDock Pro Vaccine",
            source_identifier=identifier, title=f"Vaccine sequence analysis: {project.name[:200]}",
            url="", year=None, snippet=snippet,
            metadata_json={"project_id": project.id, "project_status": project.status, "contains_raw_sequence": False},
        )
        db.add(row)
    else:
        row.title = f"Vaccine sequence analysis: {project.name[:200]}"
        row.snippet = snippet
        row.metadata_json = {"project_id": project.id, "project_status": project.status, "contains_raw_sequence": False}
        row.retrieved_at = datetime.now(timezone.utc)
    session.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return row


@router.post("/sessions/{session_id}/attach-docking-job/{job_id}", response_model=ResearchEvidenceOut, status_code=status.HTTP_201_CREATED)
def attach_docking_job(
    session_id: str, job_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    job = db.execute(select(DockingJob).where(DockingJob.id == job_id, DockingJob.user_id == user.id)).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=404, detail="Docking result not found")
    identifier = f"docking:{job.id}"
    existing = db.execute(select(ResearchEvidence).where(
        ResearchEvidence.session_id == session.id, ResearchEvidence.user_id == user.id,
        ResearchEvidence.source == "MoliDock Pro", ResearchEvidence.source_identifier == identifier,
    )).scalar_one_or_none()
    if existing:
        return existing
    result = job.result_json if isinstance(job.result_json, dict) else {}
    safe_result = {key: result[key] for key in ("modes", "contacts", "provenance", "warnings") if key in result}
    snippet = json.dumps({
        "protein_name": job.protein_name,
        "ligand_name": job.ligand_name,
        "job_status": getattr(job.status, "value", str(job.status)),
        "result_summary": safe_result,
    }, ensure_ascii=True, allow_nan=False, default=str)[:8000]
    row = ResearchEvidence(
        session_id=session.id, user_id=user.id, source="MoliDock Pro", source_identifier=identifier,
        title=f"Docking result: {job.protein_name} / {job.ligand_name}", url="", year=None,
        snippet=snippet, metadata_json={"job_status": getattr(job.status, "value", str(job.status)), "source": "owner-attached docking record"},
    )
    db.add(row)
    session.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return row


@router.post("/sessions/{session_id}/attach-compound/{compound_id}", response_model=ResearchEvidenceOut, status_code=status.HTTP_201_CREATED)
def attach_compound_record(
    session_id: str, compound_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    compound = db.execute(select(CompoundRecord).where(
        CompoundRecord.id == compound_id, CompoundRecord.user_id == user.id,
    )).scalar_one_or_none()
    if compound is None:
        raise HTTPException(status_code=404, detail="Compound record not found")
    identifier = f"compound:{compound.id}"
    existing = db.execute(select(ResearchEvidence).where(
        ResearchEvidence.session_id == session.id, ResearchEvidence.user_id == user.id,
        ResearchEvidence.source == "MoliDock Pro Compound", ResearchEvidence.source_identifier == identifier,
    )).scalar_one_or_none()
    if existing:
        return existing
    descriptors = compound.descriptor_json if isinstance(compound.descriptor_json, dict) else {}
    safe_descriptors = {
        key: descriptors.get(key) for key in (
            "molecular_formula", "molecular_weight_g_mol", "logp", "tpsa_angstrom2",
            "h_bond_donors", "h_bond_acceptors", "rotatable_bonds", "heavy_atom_count", "method",
        ) if key in descriptors
    }
    admet_summary = None
    try:
        admet_prediction = predict_admet(compound.canonical_smiles)
        admet_summary = admet_prediction.model_dump(mode="json", exclude={"smiles"})
    except HTTPException as exc:
        if exc.status_code != 503:
            raise
    snippet = json.dumps({
        "name": compound.name,
        "canonical_smiles": compound.canonical_smiles[:4000],
        "source": compound.source,
        "source_identifier": compound.source_identifier,
        "rdkit_descriptors": safe_descriptors,
        "heuristic_admet": admet_summary,
        "heuristic_admet_status": "computed" if admet_summary is not None else "unavailable; no prediction is asserted",
    }, ensure_ascii=True, allow_nan=False, default=str)[:7000]
    row = ResearchEvidence(
        session_id=session.id, user_id=user.id, source="MoliDock Pro Compound",
        source_identifier=identifier, title=f"Compound record: {compound.name}", url="", year=None,
        snippet=snippet, metadata_json={"record_id": compound.id, "source": compound.source},
    )
    db.add(row)
    session.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return row


@router.post("/sessions/{session_id}/attach-phytochemical/{record_id}", response_model=ResearchEvidenceOut, status_code=status.HTTP_201_CREATED)
def attach_phytochemical_record(
    session_id: str, record_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    """Attach only catalog identities cleared for commercial reuse and redistribution."""
    session = _owned_session(db, user, session_id)
    record = db.execute(select(PhytochemicalRecord).where(
        PhytochemicalRecord.id == record_id,
        PhytochemicalRecord.commercial_use.is_(True),
        PhytochemicalRecord.redistribution_allowed.is_(True),
    )).scalar_one_or_none()
    if record is None:
        raise HTTPException(status_code=404, detail="Eligible phytochemical catalog record not found")
    identifier = f"phytochemical:{record.id}"
    existing = db.execute(select(ResearchEvidence).where(
        ResearchEvidence.session_id == session.id,
        ResearchEvidence.user_id == user.id,
        ResearchEvidence.source == "MoliDock Pro Phytochemical",
        ResearchEvidence.source_identifier == identifier,
    )).scalar_one_or_none()
    if existing:
        return existing
    occurrences = db.execute(select(PhytochemicalOccurrence).where(
        PhytochemicalOccurrence.record_id == record.id
    ).order_by(PhytochemicalOccurrence.id).limit(5)).scalars().all()
    activities = db.execute(select(PhytochemicalActivity).where(
        PhytochemicalActivity.record_id == record.id
    ).order_by(PhytochemicalActivity.id).limit(5)).scalars().all()
    summary = {
        "record_type": "source-backed phytochemical identity",
        "name": record.name,
        "canonical_smiles": record.canonical_smiles,
        "inchikey": record.inchikey,
        "molecular_formula": record.molecular_formula,
        "molecular_weight": float(record.molecular_weight) if record.molecular_weight is not None else None,
        "provider": record.provider,
        "provider_record_id": record.provider_record_id,
        "provider_version": record.provider_version,
        "license_id": record.license_id,
        "attribution": record.attribution,
        "provenance": record.provenance_json if isinstance(record.provenance_json, dict) else {},
        "source_reported_occurrences": [{"botanical_name": o.botanical_name, "taxon_id": o.taxon_id, "plant_part": o.plant_part,
                                          "evidence_reference": o.evidence_reference, "provenance": o.provenance_json}
                                         for o in occurrences],
        "source_reported_activities": [{"activity_name": a.activity_name, "dosage_or_observation": a.dosage_or_observation,
                                         "evidence_reference": a.evidence_reference, "evidence_status": a.evidence_status,
                                         "provenance": a.provenance_json} for a in activities],
        "scientific_limitations": "Botanical occurrence and activity are source-reported observations; mechanism, safety, therapeutic efficacy, and clinical benefit are not inferred. Citations should be checked against the cited source.",
    }
    snippet = json.dumps(summary, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    if len(snippet) > 7000:
        raise HTTPException(status_code=422, detail="Phytochemical evidence exceeds the research context limit")
    row = ResearchEvidence(
        session_id=session.id, user_id=user.id, source="MoliDock Pro Phytochemical",
        source_identifier=identifier, title=f"Phytochemical record: {record.name[:200]}",
        url=str(record.provenance_json.get("source_url", ""))[:2048] if isinstance(record.provenance_json, dict) else "",
        year=None, snippet=snippet,
        metadata_json={"record_id": record.id, "provider": record.provider, "provider_version": record.provider_version,
                       "license_id": record.license_id, "redistribution_allowed": True},
    )
    db.add(row)
    session.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return row


def _finish_ai_request(
    db: Session, request_id: str, *, status_value: str, error_code: str = "",
    result: dict | None = None, message_id: str | None = None,
) -> None:
    audit = db.get(ResearchAIRequest, request_id)
    if audit is None:
        raise RuntimeError("AI request audit record disappeared.")
    audit.status = status_value
    audit.error_code = error_code
    audit.finished_at = datetime.now(timezone.utc)
    if result is not None:
        _set_ai_request_usage(audit, result)
    if message_id is not None:
        audit.message_id = message_id
    db.commit()


def _set_ai_request_usage(audit: ResearchAIRequest, result: dict) -> None:
    audit.input_tokens = result.get("input_tokens")
    audit.output_tokens = result.get("output_tokens")
    audit.estimated_cost_usd = estimate_request_cost(
        audit.input_tokens, audit.output_tokens,
        audit.input_rate_usd_per_million, audit.output_rate_usd_per_million,
    )


@router.get("/sessions/{session_id}/requests", response_model=list[ResearchAIRequestOut])
def list_research_ai_requests(
    session_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    return db.execute(select(ResearchAIRequest).where(
        ResearchAIRequest.session_id == session.id, ResearchAIRequest.user_id == user.id,
    ).order_by(desc(ResearchAIRequest.created_at), desc(ResearchAIRequest.id)).limit(100)).scalars().all()


@router.post("/sessions/{session_id}/messages", response_model=ResearchMessageOut, status_code=status.HTTP_201_CREATED)
def ask_research_assistant(
    session_id: str, payload: ResearchMessageCreate,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    row = _owned_session(db, user, session_id)
    settings = get_settings()
    state = provider_status(settings)
    audit = ResearchAIRequest(
        session_id=row.id, user_id=user.id,
        provider=state["provider"], model=(state.get("model") or settings.ai_model or "")[:120],
        prompt_version=PROMPT_VERSION, status="pending",
        input_rate_usd_per_million=(getattr(settings, "ai_cost_input_usd_per_million_tokens", None) if state["provider"] != "offline" else None),
        output_rate_usd_per_million=(getattr(settings, "ai_cost_output_usd_per_million_tokens", None) if state["provider"] != "offline" else None),
    )
    db.add(audit)
    db.commit()
    db.refresh(audit)
    request_id = audit.id

    if not state["available"]:
        _finish_ai_request(db, request_id, status_value="provider_unavailable", error_code="provider_unavailable")
        raise HTTPException(status_code=503, detail=state["message"])
    if state["external"] and (
        not row.external_data_consent
        or row.external_consent_provider != consent_scope(settings)
    ):
        _finish_ai_request(db, request_id, status_value="consent_rejected", error_code="external_consent_required")
        raise HTTPException(status_code=503, detail="Explicit external-data consent for the currently configured AI provider is required.")
    try:
        _reserve_monthly_request(db, user, settings)
    except HTTPException as exc:
        status_value = "quota_rejected" if exc.status_code == 429 else "failed"
        error_code = "quota_exceeded" if exc.status_code == 429 else "quota_reservation_failed"
        _finish_ai_request(db, request_id, status_value=status_value, error_code=error_code)
        raise

    evidence = db.execute(select(ResearchEvidence).where(
        ResearchEvidence.session_id == row.id, ResearchEvidence.user_id == user.id,
    ).order_by(desc(ResearchEvidence.retrieved_at), desc(ResearchEvidence.id)).limit(100)).scalars().all()
    prior = db.execute(select(ResearchMessage).where(
        ResearchMessage.session_id == row.id, ResearchMessage.user_id == user.id,
    ).order_by(
        desc(ResearchMessage.created_at),
        case((ResearchMessage.role == "assistant", 0), else_=1),
        desc(ResearchMessage.id),
    ).limit(8)).scalars().all()
    try:
        result = generate_answer(
            payload.question.strip(),
            [{
                "id": item.id, "source": item.source, "source_identifier": item.source_identifier,
                "year": item.year, "title": item.title, "snippet": item.snippet,
            } for item in evidence],
            [{"role": item.role, "content": item.content} for item in reversed(prior)],
            settings,
            external_consent=row.external_data_consent,
            consent_provider=row.external_consent_provider,
        )
    except ResearchProviderUnavailable as exc:
        _finish_ai_request(db, request_id, status_value="provider_unavailable", error_code="provider_unavailable")
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except ResearchProviderError as exc:
        _finish_ai_request(db, request_id, status_value="failed", error_code="invalid_provider_response")
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except Exception:
        _finish_ai_request(db, request_id, status_value="failed", error_code="provider_internal_error")
        raise HTTPException(status_code=502, detail="AI provider request failed.") from None

    try:
        user_message = ResearchMessage(
            session_id=row.id, user_id=user.id, role="user", content=payload.question.strip(),
            provider="local_application", prompt_version=PROMPT_VERSION,
        )
        assistant_message = ResearchMessage(
            session_id=row.id, user_id=user.id, role="assistant", content=result["answer"],
            provider=result["provider"], model=result["model"], prompt_version=PROMPT_VERSION,
            input_tokens=result["input_tokens"], output_tokens=result["output_tokens"],
            evidence_ids=result["evidence_ids"],
        )
        db.add_all([user_message, assistant_message])
        db.flush()
        row.updated_at = datetime.now(timezone.utc)
        if row.title == "Research conversation":
            row.title = re.sub(r"\s+", " ", payload.question.strip())[:80]
        audit = db.get(ResearchAIRequest, request_id)
        if audit is None:
            raise RuntimeError("AI request audit record disappeared.")
        audit.status = "succeeded"
        audit.message_id = assistant_message.id
        _set_ai_request_usage(audit, result)
        audit.finished_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(assistant_message)
        return assistant_message
    except Exception:
        db.rollback()
        try:
            _finish_ai_request(
                db, request_id, status_value="persistence_failed",
                error_code="conversation_persistence_failed", result=result,
            )
        except Exception:
            db.rollback()
        raise HTTPException(status_code=500, detail="Could not save research conversation.") from None


def _report_snapshot(
    session: ResearchSession, messages: list[ResearchMessage],
    evidence: list[ResearchEvidence], hypotheses: list[ResearchHypothesis],
    experiment_plans: list[ResearchExperimentPlan],
) -> str:
    lines = [
        f"# {_markdown_escape(session.title)} research report",
        "",
        "This is a deterministic snapshot of saved application records. It is not an expert-reviewed scientific conclusion.",
        "Docking scores are computational estimates, ADMET flags are heuristics, and no experimental validation is implied.",
        "",
        "## Conversation and interpretations",
        "",
    ]
    for message in messages[-40:]:
        lines.extend([
            f"### {'AI-generated interpretation' if message.role == 'assistant' else 'User record'} — {message.created_at.isoformat()}",
            "",
            _markdown_escape(message.content[:3000]),
            "",
        ])
    lines.extend(["## User-recorded hypotheses", ""])
    if not hypotheses:
        lines.extend(["No hypotheses were recorded for this report snapshot.", ""])
    for item in hypotheses[:40]:
        lines.extend([
            f"### {_markdown_escape(item.title)}",
            "",
            f"Workflow status: {_markdown_escape(item.review_status)}",
            "",
            _markdown_escape(item.statement[:3000]),
        ])
        if item.rationale:
            lines.extend(["", f"Rationale: {_markdown_escape(item.rationale[:2500])}"])
        if item.evidence_ids:
            lines.extend(["", f"Evidence record IDs: {_markdown_escape(', '.join(item.evidence_ids))}"])
        lines.append("")
    lines.extend(["## Human-reviewed experiment plans", ""])
    if not experiment_plans:
        lines.extend(["No experiment plans were recorded for this report snapshot.", ""])
    for plan in experiment_plans[:40]:
        lines.extend([
            f"### {_markdown_escape(plan.title)}",
            "",
            f"Workflow status: {_markdown_escape(plan.status)}",
            "",
            f"Objective: {_markdown_escape(plan.objective[:2500])}",
            "",
        ])
        for index, step in enumerate(plan.steps_json[:12], start=1):
            lines.append(f"{index}. {_markdown_escape(str(step)[:1000])}")
        if plan.evidence_ids:
            lines.extend(["", f"Evidence record IDs: {_markdown_escape(', '.join(plan.evidence_ids))}"])
        if plan.source_message_id:
            lines.extend(["", f"Assistant source message ID: {_markdown_escape(plan.source_message_id)}"])
        lines.append("")
    lines.extend(["## Evidence and computational records", ""])
    for item in evidence[:40]:
        lines.extend([
            f"### {_markdown_escape(item.title)}",
            "",
            f"Source: {_markdown_escape(item.source)}; identifier: {_markdown_escape(item.source_identifier)}; retrieved: {item.retrieved_at.isoformat()}",
        ])
        if item.year:
            lines.append(f"Publication year: {item.year}")
        if item.url:
            lines.append(f"Source URL: {_markdown_escape(item.url)}")
        if item.snippet:
            lines.extend(["", _markdown_escape(item.snippet[:2500])])
        lines.append("")
    return "\n".join(lines)[:30000]


def _owned_report_revision(db: Session, user: User, session_id: str, report_key: str, revision: int | None = None) -> ResearchReport:
    query = select(ResearchReport).where(
        ResearchReport.session_id == session_id,
        ResearchReport.user_id == user.id,
        ResearchReport.report_key == report_key,
    )
    if revision is None:
        query = query.order_by(desc(ResearchReport.revision)).limit(1)
    else:
        query = query.where(ResearchReport.revision == revision)
    report = db.execute(query).scalar_one_or_none()
    if report is None:
        raise HTTPException(status_code=404, detail="Research report not found")
    return report


@router.get("/sessions/{session_id}/hypotheses", response_model=list[ResearchHypothesisOut])
def list_research_hypotheses(session_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    session = _owned_session(db, user, session_id)
    return db.execute(select(ResearchHypothesis).where(
        ResearchHypothesis.session_id == session.id, ResearchHypothesis.user_id == user.id,
    ).order_by(desc(ResearchHypothesis.updated_at), desc(ResearchHypothesis.id)).limit(100)).scalars().all()


@router.post("/sessions/{session_id}/hypotheses", response_model=ResearchHypothesisOut, status_code=status.HTTP_201_CREATED)
def create_research_hypothesis(
    session_id: str, payload: ResearchHypothesisCreate,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    if payload.evidence_ids:
        owned_ids = set(db.execute(select(ResearchEvidence.id).where(
            ResearchEvidence.session_id == session.id,
            ResearchEvidence.user_id == user.id,
            ResearchEvidence.id.in_(payload.evidence_ids),
        )).scalars().all())
        if owned_ids != set(payload.evidence_ids):
            raise HTTPException(status_code=422, detail="Hypothesis references evidence outside this research session.")
    row = ResearchHypothesis(
        session_id=session.id, user_id=user.id, title=payload.title,
        statement=payload.statement, rationale=payload.rationale,
        evidence_ids=payload.evidence_ids, review_status="unreviewed",
    )
    session.updated_at = datetime.now(timezone.utc)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.patch("/sessions/{session_id}/hypotheses/{hypothesis_id}", response_model=ResearchHypothesisOut)
def review_research_hypothesis(
    session_id: str, hypothesis_id: str, payload: ResearchHypothesisDecision,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    row = db.execute(select(ResearchHypothesis).where(
        ResearchHypothesis.id == hypothesis_id, ResearchHypothesis.session_id == session.id,
        ResearchHypothesis.user_id == user.id,
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Research hypothesis not found")
    row.review_status = payload.review_status
    row.updated_at = datetime.now(timezone.utc)
    session.updated_at = row.updated_at
    db.commit()
    db.refresh(row)
    return row


@router.get("/sessions/{session_id}/experiment-plans", response_model=list[ResearchExperimentPlanOut])
def list_experiment_plans(session_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    session = _owned_session(db, user, session_id)
    return db.execute(select(ResearchExperimentPlan).where(
        ResearchExperimentPlan.session_id == session.id, ResearchExperimentPlan.user_id == user.id,
    ).order_by(desc(ResearchExperimentPlan.updated_at), desc(ResearchExperimentPlan.id)).limit(100)).scalars().all()


@router.post("/sessions/{session_id}/experiment-plans", response_model=ResearchExperimentPlanOut, status_code=status.HTTP_201_CREATED)
def create_experiment_plan(
    session_id: str, payload: ResearchExperimentPlanCreate,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    source_message = None
    if payload.source_message_id:
        source_message = db.execute(select(ResearchMessage).where(
            ResearchMessage.id == payload.source_message_id,
            ResearchMessage.session_id == session.id,
            ResearchMessage.user_id == user.id,
            ResearchMessage.role == "assistant",
        )).scalar_one_or_none()
        if source_message is None:
            raise HTTPException(status_code=422, detail="Experiment plan source must be an assistant response in this research session.")
    if payload.evidence_ids:
        owned_ids = set(db.execute(select(ResearchEvidence.id).where(
            ResearchEvidence.session_id == session.id,
            ResearchEvidence.user_id == user.id,
            ResearchEvidence.id.in_(payload.evidence_ids),
        )).scalars().all())
        if owned_ids != set(payload.evidence_ids):
            raise HTTPException(status_code=422, detail="Experiment plan references evidence outside this research session.")
        if source_message and not set(payload.evidence_ids).issubset(set(source_message.evidence_ids or [])):
            raise HTTPException(status_code=422, detail="Experiment plan evidence must have been attached to its assistant source response.")
    row = ResearchExperimentPlan(
        session_id=session.id, user_id=user.id,
        source_message_id=source_message.id if source_message else None,
        title=payload.title, objective=payload.objective, steps_json=payload.steps,
        evidence_ids=payload.evidence_ids, status="proposed",
    )
    session.updated_at = datetime.now(timezone.utc)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.patch("/sessions/{session_id}/experiment-plans/{plan_id}", response_model=ResearchExperimentPlanOut)
def review_experiment_plan(
    session_id: str, plan_id: str, payload: ResearchExperimentPlanDecision,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    row = db.execute(select(ResearchExperimentPlan).where(
        ResearchExperimentPlan.id == plan_id,
        ResearchExperimentPlan.session_id == session.id,
        ResearchExperimentPlan.user_id == user.id,
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Experiment plan not found")
    if row.status == "completed" and payload.status != "completed":
        raise HTTPException(status_code=409, detail="Completed experiment plans are terminal.")
    if payload.status == "completed" and row.status != "approved":
        raise HTTPException(status_code=409, detail="Only an approved experiment plan can be marked completed.")
    now = datetime.now(timezone.utc)
    row.status = payload.status
    row.reviewed_at = now
    row.reviewed_by_user_id = user.id
    row.updated_at = now
    session.updated_at = now
    db.commit()
    db.refresh(row)
    return row


@router.get("/sessions/{session_id}/reports", response_model=list[ResearchReportOut])
def list_research_reports(session_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    session = _owned_session(db, user, session_id)
    return db.execute(select(ResearchReport).where(
        ResearchReport.session_id == session.id, ResearchReport.user_id == user.id,
    ).order_by(desc(ResearchReport.created_at), desc(ResearchReport.revision)).limit(100)).scalars().all()


@router.post("/sessions/{session_id}/reports", response_model=ResearchReportOut, status_code=status.HTTP_201_CREATED)
def create_research_report(
    session_id: str, payload: ResearchReportCreate,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    report_key = str(uuid.uuid4())
    content = payload.content_markdown
    if content is None:
        messages = db.execute(select(ResearchMessage).where(
            ResearchMessage.session_id == session.id, ResearchMessage.user_id == user.id,
        ).order_by(ResearchMessage.created_at, case((ResearchMessage.role == "user", 0), else_=1)).limit(40)).scalars().all()
        evidence = db.execute(select(ResearchEvidence).where(
            ResearchEvidence.session_id == session.id, ResearchEvidence.user_id == user.id,
        ).order_by(ResearchEvidence.retrieved_at).limit(40)).scalars().all()
        hypotheses = db.execute(select(ResearchHypothesis).where(
            ResearchHypothesis.session_id == session.id, ResearchHypothesis.user_id == user.id,
        ).order_by(ResearchHypothesis.created_at).limit(40)).scalars().all()
        experiment_plans = db.execute(select(ResearchExperimentPlan).where(
            ResearchExperimentPlan.session_id == session.id, ResearchExperimentPlan.user_id == user.id,
        ).order_by(ResearchExperimentPlan.created_at).limit(40)).scalars().all()
        content = _report_snapshot(session, messages, evidence, hypotheses, experiment_plans)
    row = ResearchReport(
        session_id=session.id, user_id=user.id, report_key=report_key,
        revision=1, title=payload.title, content_markdown=content, status="draft",
    )
    session.updated_at = datetime.now(timezone.utc)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.put("/sessions/{session_id}/reports/{report_key}", response_model=ResearchReportOut, status_code=status.HTTP_201_CREATED)
def create_research_report_revision(
    session_id: str, report_key: str, payload: ResearchReportRevisionCreate,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = db.execute(select(ResearchSession).where(
        ResearchSession.id == session_id, ResearchSession.user_id == user.id,
    ).with_for_update()).scalar_one_or_none()
    if session is None:
        raise HTTPException(status_code=404, detail="Research session not found")
    previous = _owned_report_revision(db, user, session.id, report_key)
    row = ResearchReport(
        session_id=session.id, user_id=user.id, report_key=report_key,
        revision=previous.revision + 1, title=payload.title,
        content_markdown=payload.content_markdown, status="draft",
    )
    session.updated_at = datetime.now(timezone.utc)
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A report revision was saved concurrently; reload before editing again.") from None
    db.refresh(row)
    return row


@router.patch("/sessions/{session_id}/reports/{report_key}/revisions/{revision}/approval", response_model=ResearchReportOut)
def set_research_report_approval(
    session_id: str, report_key: str, revision: int, payload: ResearchReportApproval,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = db.execute(select(ResearchSession).where(
        ResearchSession.id == session_id, ResearchSession.user_id == user.id,
    ).with_for_update()).scalar_one_or_none()
    if session is None:
        raise HTTPException(status_code=404, detail="Research session not found")
    row = _owned_report_revision(db, user, session.id, report_key, revision)
    latest = _owned_report_revision(db, user, session.id, report_key)
    if payload.approved and latest.revision != row.revision:
        raise HTTPException(status_code=409, detail="Only the latest report revision can be approved.")
    if payload.approved:
        db.query(ResearchReport).filter(
            ResearchReport.session_id == session.id, ResearchReport.user_id == user.id,
            ResearchReport.report_key == report_key, ResearchReport.status == "approved",
        ).update({ResearchReport.status: "superseded"}, synchronize_session=False)
        row.status = "approved"
        row.approved_at = datetime.now(timezone.utc)
        row.approved_by_user_id = user.id
    else:
        row.status = "draft"
        row.approved_at = None
        row.approved_by_user_id = None
    session.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return row


@router.get("/sessions/{session_id}/reports/{report_key}/revisions/{revision}/export")
def export_research_report(
    session_id: str, report_key: str, revision: int,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    report = _owned_report_revision(db, user, session.id, report_key, revision)
    return Response(
        content=report.content_markdown, media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="report-{report.id}-v{report.revision}.md"',
            "X-Content-Type-Options": "nosniff",
            "X-Research-Report-Revision": str(report.revision),
            "X-Research-Report-Status": report.status,
        },
    )


@router.get("/sessions/{session_id}/reports/{report_key}/revisions/{revision}/export.docx")
def export_research_report_docx(
    session_id: str, report_key: str, revision: int,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    session = _owned_session(db, user, session_id)
    report = _owned_report_revision(db, user, session.id, report_key, revision)
    try:
        content = build_research_report_docx(
            title=report.title, markdown=report.content_markdown,
            revision=report.revision, status=report.status,
        )
    except ValueError:
        raise HTTPException(status_code=422, detail="Research report cannot be exported as DOCX.") from None
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f'attachment; filename="report-{report.id}-v{report.revision}.docx"',
            "X-Content-Type-Options": "nosniff",
            "X-Research-Report-Revision": str(report.revision),
            "X-Research-Report-Status": report.status,
        },
    )


@router.get("/sessions/{session_id}/export")
def export_session(session_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = _owned_session(db, user, session_id)
    messages = db.execute(select(ResearchMessage).where(
        ResearchMessage.session_id == row.id, ResearchMessage.user_id == user.id,
    ).order_by(ResearchMessage.created_at, ResearchMessage.id).limit(200)).scalars().all()
    evidence = db.execute(select(ResearchEvidence).where(
        ResearchEvidence.session_id == row.id, ResearchEvidence.user_id == user.id,
    ).order_by(ResearchEvidence.retrieved_at).limit(100)).scalars().all()
    lines = [f"# Research conversation: {_markdown_escape(row.title)}", "", "AI-generated interpretation is labeled; computational and heuristic results are not experimentally validated.", "", "## Conversation", ""]
    for message in messages:
        lines.extend([f"### {message.role.title()} ({message.created_at.isoformat()})", "", _markdown_escape(message.content), ""])
    lines.extend(["## Evidence records", ""])
    for item in evidence:
        safe_title = _markdown_escape(item.title.replace("\n", " "))
        lines.extend([
            f"- {safe_title} - {_markdown_escape(item.source)} {_markdown_escape(item.source_identifier)}; retrieved {item.retrieved_at.isoformat()}",
            f"  Source URL: {_markdown_escape(item.url) if item.url else 'not applicable'}",
            f"  {_markdown_escape(item.snippet.replace(chr(10), ' ')[:800])}",
        ])
    return Response(content="\n".join(lines), media_type="text/markdown; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="research-{row.id}.md"',
        "X-Content-Type-Options": "nosniff",
    })
