"""Shared owner-scoped hit, lead, and lead-optimization review workflows."""

from datetime import datetime, timezone
import hashlib
import math

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.config import get_settings
from app.deps import get_current_user
from app.models import (
    CompoundRecord,
    DiscoveryCandidateReview,
    RDPLMIProject,
    ScreeningCampaign,
    ScreeningCampaignItem,
    User,
)
from app.schemas_discovery import CandidateReviewCreate, CandidateReviewDecision, CandidateReviewOut, CandidateReviewSummaryOut
from app.services.openbabel_identity import OpenBabelIdentityError, analyze_smiles_identity
from app.services.pdbqt import PDBQTValidationError, validate_ligand_pdbqt_text


router = APIRouter(prefix="/discovery/candidates", tags=["drug discovery candidates"])


def _owned_candidate(db: Session, candidate_id: str, user: User) -> DiscoveryCandidateReview:
    record = db.get(DiscoveryCandidateReview, candidate_id)
    if record is None or record.user_id != user.id:
        raise HTTPException(status_code=404, detail="Candidate review record not found")
    return record


def _screening_evidence(db: Session, payload: CandidateReviewCreate, user: User, compound: CompoundRecord):
    if compound is None:
        raise HTTPException(status_code=422, detail="Campaign docking results must be linked to their registered compound identity.")
    if not payload.screening_campaign_id or not payload.screening_item_id:
        raise HTTPException(status_code=422, detail="Computational hit records require a completed owned screening campaign item.")
    campaign = db.get(ScreeningCampaign, payload.screening_campaign_id)
    if campaign is None or campaign.user_id != user.id:
        raise HTTPException(status_code=404, detail="Screening campaign not found")
    if campaign.status not in {"completed", "completed_with_failures"}:
        raise HTTPException(status_code=409, detail="Screening evidence is available only after the campaign is terminal.")
    item = db.execute(select(ScreeningCampaignItem).where(
        ScreeningCampaignItem.id == payload.screening_item_id,
        ScreeningCampaignItem.campaign_id == campaign.id,
        ScreeningCampaignItem.compound_id == compound.id,
    )).scalar_one_or_none()
    if item is None:
        raise HTTPException(status_code=404, detail="Campaign result does not match this compound.")
    if item.status != "completed":
        raise HTTPException(status_code=409, detail="Only successfully completed docking results can be reviewed as computational hits.")
    result = item.result_json or {}
    affinity = result.get("best_affinity_kcal_mol")
    if not isinstance(affinity, (int, float)) or isinstance(affinity, bool) or not math.isfinite(affinity):
        raise HTTPException(status_code=422, detail="Completed result has no finite recorded docking affinity.")
    return campaign, item, {
        "evidence_origin": "completed_virtual_screening_result",
        "result_class": "computational_prediction",
        "campaign_id": campaign.id,
        "campaign_item_id": item.id,
        "source_job_id": item.job_id,
        "target_review": campaign.target_review_json,
        "docking_affinity_kcal_mol": affinity,
        "result_provenance": result.get("provenance", {}),
        "limitations": ["Docking affinity is not experimental binding affinity or evidence of therapeutic efficacy."],
    }


@router.post("", response_model=CandidateReviewOut, status_code=status.HTTP_201_CREATED)
def create_candidate_review(payload: CandidateReviewCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if not get_settings().release_rdplmi_enabled and (payload.rdplmi_project_id or payload.rdplmi_candidate_id):
        raise HTTPException(status_code=404, detail="The requested candidate lineage is unavailable.")
    compound = None
    if payload.compound_id:
        compound = db.execute(select(CompoundRecord).where(
            CompoundRecord.id == payload.compound_id, CompoundRecord.user_id == user.id,
        )).scalar_one_or_none()
        if compound is None:
            raise HTTPException(status_code=404, detail="Owned compound record not found")
    structure_input = payload.structure_input.strip()
    structure_format = payload.structure_format
    structure_name = payload.structure_name.strip() or (compound.name if compound else "")
    chemical_identity = None
    if structure_input and structure_format == "smiles" and len(structure_input) > 4000:
        raise HTTPException(status_code=413, detail="Direct SMILES input exceeds 4,000 characters.")
    if structure_input and structure_format == "pdbqt":
        try:
            validate_ligand_pdbqt_text(structure_input)
        except PDBQTValidationError as exc:
            raise HTTPException(status_code=422, detail=f"Prepared ligand PDBQT failed syntax and coordinate validation: {exc}") from exc
        structure_validation_status = "pdbqt_syntax_coordinates_validated_chemical_identity_unverified"
    elif structure_input and structure_format == "smiles":
        try:
            chemical_identity = analyze_smiles_identity(structure_input)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"SMILES identity parsing failed: {exc}") from exc
        except OpenBabelIdentityError:
            structure_validation_status = "structure_identity_unverified_engine_unavailable"
        else:
            structure_validation_status = "openbabel_identity_parsed_activity_unverified"
    elif structure_input:
        structure_validation_status = "security_blocked_rdkit_chemistry_validation"
    else:
        structure_validation_status = "inherited_from_owner_compound_record_not_revalidated_here"
    identity_text = compound.canonical_smiles if compound else (chemical_identity["canonical_smiles"] if chemical_identity else structure_input)
    structure_hash = hashlib.sha256(identity_text.encode("utf-8")).hexdigest()

    parent = None
    if payload.stage == "hit":
        if payload.parent_candidate_id:
            raise HTTPException(status_code=422, detail="Hit identification is a root stage and cannot have a parent candidate.")
        if payload.evidence_class == "computational_screening":
            campaign, item, provenance = _screening_evidence(db, payload, user, compound)
        else:
            if payload.screening_campaign_id or payload.screening_item_id:
                raise HTTPException(status_code=422, detail="External evidence records must not include screening result identifiers.")
            if not payload.evidence_reference.strip():
                raise HTTPException(status_code=422, detail="External evidence requires a source reference.")
            campaign = item = None
            provenance = {
                "evidence_origin": "researcher_submitted_source",
                "result_class": "unverified_research_claim" if payload.evidence_class in {"experimental_assay_claim", "literature_claim"} else "researcher_assessment_not_independently_verified",
                "source_reference": payload.evidence_reference.strip(),
                "limitations": ["Source claim and experimental status have not been independently verified."],
            }
    else:
        required_parent_stage = "hit" if payload.stage == "lead" else "lead"
        if payload.parent_candidate_id:
            parent = db.get(DiscoveryCandidateReview, payload.parent_candidate_id)
            if parent is None or parent.user_id != user.id:
                raise HTTPException(status_code=404, detail="Owned parent candidate not found")
            if parent.stage != required_parent_stage or parent.decision != "accepted":
                raise HTTPException(status_code=409, detail=f"An accepted {required_parent_stage} parent is required when choosing internal progression.")
        if payload.evidence_class == "computational_screening":
            campaign, item, provenance = _screening_evidence(db, payload, user, compound)
        else:
            if payload.screening_campaign_id or payload.screening_item_id:
                raise HTTPException(status_code=422, detail="Provide both a completed campaign result and computational screening evidence class.")
            if payload.evidence_class in {"experimental_assay_claim", "literature_claim"} and not payload.evidence_reference.strip():
                raise HTTPException(status_code=422, detail="Literature and experimental claims require a source reference.")
            campaign = item = None
            provenance = {
                "evidence_origin": "researcher_assessment",
                "result_class": "review_record_not_new_calculation",
                "submitted_evidence_class": payload.evidence_class,
                "submitted_claim_status": "unverified" if payload.evidence_class in {"experimental_assay_claim", "literature_claim"} else "not_applicable",
                "parent_candidate_id": parent.id if parent else None,
                "limitations": ["No new potency, ADMET, QSAR, docking, or optimization calculation was performed by creating this review."],
            }

    rdplmi_project = None
    if payload.rdplmi_project_id:
        rdplmi_project = db.get(RDPLMIProject, payload.rdplmi_project_id)
        if rdplmi_project is None or rdplmi_project.user_id != user.id:
            raise HTTPException(status_code=404, detail="Owned RDPLMI project not found")
        if payload.rdplmi_candidate_id:
            shortlist = (rdplmi_project.investigation_state or {}).get("candidate_shortlist", [])
            candidate = next((row for row in shortlist if row.get("candidate_id") == payload.rdplmi_candidate_id), None)
            if compound is None or candidate is None or candidate.get("source_record_id") != compound.id:
                raise HTTPException(status_code=409, detail="The selected RDPLMI shortlist entry must link to this owned compound record.")
            if candidate.get("review_status") != "prioritize_for_followup":
                raise HTTPException(status_code=409, detail="RDPLMI shortlist candidates require researcher prioritization when explicitly linked.")
    elif payload.rdplmi_candidate_id:
        raise HTTPException(status_code=422, detail="RDPLMI candidate identifiers require an RDPLMI project.")

    provenance.update({
        "compound_name_snapshot": compound.name if compound else structure_name,
        "compound_source": compound.source if compound else "researcher_direct_input",
        "compound_source_identifier": compound.source_identifier if compound else payload.evidence_reference.strip(),
        "structure_sha256": structure_hash,
        "structure_validation_status": structure_validation_status,
        "identity_note": (
            "Open Babel parsed and canonicalized the supplied SMILES and returned a formula, average molecular mass, and InChIKey. This does not establish biological activity, stereochemical correctness, ADMET, or experimental validity."
            if chemical_identity else
            "Structure input is hashed for lineage. Hashing does not establish chemical identity; identity remains unverified where no compatible parser is available."
        ),
        "chemical_identity": chemical_identity,
        "rdplmi_project_id": rdplmi_project.id if rdplmi_project else None,
        "rdplmi_candidate_id": payload.rdplmi_candidate_id,
    })
    if payload.stage == "optimization" and parent is not None:
        parent_structure_hash = (parent.provenance_json or {}).get("structure_sha256")
        if not parent_structure_hash:
            raise HTTPException(status_code=409, detail="The selected parent has no structure identity snapshot for analog comparison.")
        if parent_structure_hash == provenance["structure_sha256"]:
            raise HTTPException(status_code=422, detail="Lead optimization requires a separately registered structure string; reusing the parent compound is not a structural modification.")
        provenance["parent_structure_sha256"] = parent_structure_hash
        provenance["structure_change_status"] = "distinct_structure_input_not_chemically_revalidated"
    record = DiscoveryCandidateReview(
        user_id=user.id,
        stage=payload.stage,
        compound_id=compound.id if compound else None,
        structure_name=structure_name,
        structure_input=structure_input,
        structure_format=structure_format,
        structure_validation_status=structure_validation_status,
        campaign_id=campaign.id if campaign else None,
        campaign_item_id=item.id if item else None,
        rdplmi_project_id=rdplmi_project.id if rdplmi_project else None,
        rdplmi_candidate_id=payload.rdplmi_candidate_id,
        parent_candidate_id=parent.id if parent else None,
        decision="pending",
        evidence_class=payload.evidence_class,
        evidence_reference=payload.evidence_reference.strip(),
        evidence_summary=payload.evidence_summary.strip(),
        criteria_json=payload.criteria,
        rationale=payload.rationale.strip(),
        provenance_json=provenance,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


@router.get("", response_model=list[CandidateReviewSummaryOut])
def list_candidate_reviews(
    stage: str | None = Query(default=None, pattern="^(hit|lead|optimization)$"),
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    query = select(DiscoveryCandidateReview).where(DiscoveryCandidateReview.user_id == user.id)
    if stage:
        query = query.where(DiscoveryCandidateReview.stage == stage)
    return db.execute(query.order_by(desc(DiscoveryCandidateReview.updated_at)).limit(200)).scalars().all()


@router.get("/{candidate_id}", response_model=CandidateReviewOut)
def get_candidate_review(candidate_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _owned_candidate(db, candidate_id, user)


@router.post("/{candidate_id}/decision", response_model=CandidateReviewOut)
def decide_candidate(candidate_id: str, payload: CandidateReviewDecision, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    record = _owned_candidate(db, candidate_id, user)
    prior = list((record.provenance_json or {}).get("decision_history", []))
    prior.append({"decision": record.decision, "rationale": record.rationale, "recorded_at": record.updated_at.isoformat()})
    record.provenance_json = {**(record.provenance_json or {}), "decision_history": prior[-20:]}
    record.decision = payload.decision
    record.rationale = payload.rationale.strip()
    record.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(record)
    return record
