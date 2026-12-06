from fastapi import APIRouter, Depends, HTTPException, Query, status
from datetime import datetime, timezone
import hashlib
import json
import uuid

import requests
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import CandidateAnalysisRun, CompoundRecord, DockingJob, RDPLMIDiscoveryRun, RDPLMIProject, RDPLMIProjectEvidence, RDPLMIRecord, ScientificExecutionJob, ScreeningCampaign, ScreeningCampaignItem, User
from app.services.openbabel_identity import OpenBabelIdentityError, analyze_smiles_identity
from app.schemas_rdplmi import (
    RDPLMIConsentUpdate, RDPLMIDiscoveryRunOut, RDPLMILiteratureSearch,
    RDPLMIProjectCreate, RDPLMIProjectOut, RDPLMIProjectUpdate,
    RDPLMIRecordOut, RDPLMIResearchRecord, RDPLMISelectCompound, RDPLMISelectDisease,
    RDPLMISelectSmilesIdentity, RDPLMITargetReview, RDPLMIShortlistCoconut,
    RDPLMIShortlistLibraryCompound, RDPLMIShortlistRemove,
    RDPLMIShortlistReview,
    RDPLMIShortlistTargetAssignment,
    RDPLMIShortlistEvidenceLink,
    RDPLMISelectStructureCandidate,
    RDPLMIWorkflowModeUpdate, RDPLMIStageReview, RDPLMIWorkflowDiscoveryOutput, RDPLMIWorkflowResultOutput,
)
from app.services.literature import search_pubmed
from app.services.ontology import OntologyProviderError, search_mondo_diseases
from app.services.opentargets import OpenTargetsProviderError, search_disease_targets
from app.routers.pubchem import search_compound as search_pubchem_compound
from app.services.coconut_catalog import CatalogUnavailable, get_catalog_record as get_coconut_catalog_record
from app.config import get_settings
from app.services.scientific_data_gateway import target_protein_structure_search


router = APIRouter(prefix="/rdplmi", tags=["RDPLMI - Rare Disease Research"])

REVIEW_REQUIRED = [
    "Verify that the source supports the exact statement attributed to it.",
    "Confirm botanical taxonomy, plant part, preparation, and compound identity independently.",
    "Verify disease and target identifiers against authoritative databases.",
    "Treat any docking result as hypothesis-generating computational evidence only.",
]
MAX_RDPLMI_SHORTLIST = 100

# The plan is a contract over existing operations. It intentionally does not
# implement or simulate scientific algorithms inside the orchestration layer.
WORKFLOW_STAGES = [
    ("objective", "Research objective", [], "research_plan", True),
    ("disease_context", "Disease context", [], "disease_identification", False),
    ("target_discovery", "Target discovery", ["disease_context"], "target_discovery", False),
    ("target_review", "Target evidence review", ["target_discovery"], "target_review", True),
    ("target_selection", "Researcher target selection", ["target_review"], "target_selection", True),
    ("structure_discovery", "Protein structure discovery", ["target_selection"], "protein_structure_search", False),
    ("structure_validation", "Structure validation", ["structure_discovery"], "protein_structure_validation", True),
    ("receptor_preparation", "Receptor preparation", ["structure_validation"], "receptor_preparation", False),
    ("compound_discovery", "Compound discovery", [], "compound_search", False),
    ("compound_identity", "Chemical identity confirmation", ["compound_discovery"], "chemical_identity", True),
    ("ligand_preparation", "Ligand preparation", ["compound_identity"], "ligand_preparation", False),
    ("screening", "Virtual screening", ["receptor_preparation", "ligand_preparation"], "virtual_screening", False),
    ("docking", "Molecular docking", ["receptor_preparation", "ligand_preparation"], "molecular_docking", True),
    ("hit_review", "Hit identification", ["screening", "docking"], "hit_selection", True),
    ("lead_review", "Lead identification", ["hit_review"], "lead_selection", True),
    ("admet_selectivity", "ADMET and selectivity", ["lead_review"], "admet", False),
    ("optimization", "Lead optimization", ["lead_review"], "lead_optimization", True),
    ("modelling", "Molecular modelling", ["optimization"], "molecular_modelling", False),
    ("evidence_review", "Scientific evidence review", [], "evidence_review", True),
    ("decisions_report", "Research decisions and report", ["evidence_review"], "research_reporting", True),
]
WORKFLOW_OPERATIONS = {
    "disease_identification": "disease-resolution", "target_discovery": "target-discovery",
    "target_review": "target-review", "target_selection": "target-selection",
    "protein_structure_search": "target-structures", "compound_search": "compound-discovery",
    "chemical_identity": "compound-identity", "molecular_docking": "docking",
}
WORKFLOW_DISCOVERY_CAPABILITIES = {
    "disease_context": {"disease_resolution"}, "target_discovery": {"disease_target_associations"},
    "structure_discovery": {"target_structure_candidates"},
    "compound_discovery": {"compound_identity_resolution", "smiles_identity_resolution"},
    "compound_identity": {"compound_identity_resolution", "smiles_identity_resolution"},
}
WORKFLOW_RESULT_COMPATIBILITY = {
    "screening": {"screening_campaign": "virtual_screening"},
    "docking": {"docking_job": "molecular_docking"},
    "hit_review": {"candidate_analysis_run": "hit"},
    "lead_review": {"candidate_analysis_run": "lead"},
    "optimization": {"candidate_analysis_run": "optimization"},
    "modelling": {"scientific_execution_job": "mm_minimize"},
}


def _workflow_result_record(db: Session, result_type: str, result_id: str, user_id: int):
    """Return a completed, owner-scoped result and a canonical digest payload."""
    if result_type == "screening_campaign":
        row = db.get(ScreeningCampaign, result_id)
        if row is None or row.user_id != user_id or row.status not in {"completed", "completed_with_failures"}:
            return None, None
        items = db.execute(
            select(ScreeningCampaignItem).where(ScreeningCampaignItem.campaign_id == row.id)
            .order_by(ScreeningCampaignItem.created_at, ScreeningCampaignItem.id)
        ).scalars().all()
        completed_items = [item for item in items if item.status == "completed" and isinstance(item.result_json, dict) and item.result_json]
        if not completed_items:
            return None, None
        snapshot = {
            "owner_id": row.user_id, "status": row.status, "title": row.title,
            "source_job_id": row.source_job_id, "target_review": row.target_review_json,
            "compound_ids": row.compound_ids_json, "parameters": row.parameters_json,
            "resource_estimate": row.resource_estimate_json,
            "items": [{"id": item.id, "compound_id": item.compound_id, "structure_name": item.structure_name,
                       "status": item.status, "job_id": item.job_id, "result": item.result_json,
                       "updated_at": item.updated_at.isoformat() if item.updated_at else None}
                      for item in items],
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
    elif result_type == "docking_job":
        row = db.get(DockingJob, result_id)
        if row is None or row.user_id != user_id or getattr(row.status, "value", row.status) != "completed":
            return None, None
        snapshot = {"owner_id": row.user_id, "status": "completed", "input": row.input_json,
                    "result": row.result_json, "updated_at": row.updated_at.isoformat() if row.updated_at else None}
    elif result_type == "scientific_execution_job":
        row = db.get(ScientificExecutionJob, result_id)
        if row is None or row.owner_id != user_id or row.status != "completed":
            return None, None
        snapshot = {"owner_id": row.owner_id, "operation": row.operation, "status": row.status,
                    "input": row.input_json, "result": row.result_json,
                    "updated_at": row.updated_at.isoformat() if row.updated_at else None}
    elif result_type == "candidate_analysis_run":
        row = db.get(CandidateAnalysisRun, result_id)
        if row is None or row.user_id != user_id:
            return None, None
        snapshot = {"owner_id": row.user_id, "stage": row.stage, "input": row.input_json,
                    "result": row.result_json, "created_at": row.created_at.isoformat() if row.created_at else None}
    else:
        return None, None
    result = snapshot.get("result")
    has_campaign_results = result_type == "screening_campaign" and bool(snapshot.get("items"))
    if not has_campaign_results and (not isinstance(result, dict) or not result):
        return None, None
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()
    return row, {"digest": digest, "snapshot": snapshot}


def _shortlist(project: RDPLMIProject) -> list[dict]:
    value = (project.investigation_state or {}).get("candidate_shortlist", [])
    if (not isinstance(value, list) or len(value) > MAX_RDPLMI_SHORTLIST
            or any(not isinstance(item, dict) or not isinstance(item.get("candidate_id"), str) for item in value)):
        raise HTTPException(status_code=409, detail="The saved candidate shortlist has an incompatible state; no changes were made.")
    return value


def _add_shortlist_candidate(project: RDPLMIProject, candidate: dict, db: Session) -> dict:
    rows = list(_shortlist(project))
    existing = next((row for row in rows if row.get("candidate_id") == candidate["candidate_id"]), None)
    if existing is not None:
        return {"created": False, "candidate": existing, "items": rows, "limit": MAX_RDPLMI_SHORTLIST}
    if len(rows) >= MAX_RDPLMI_SHORTLIST:
        raise HTTPException(status_code=409, detail=f"This project has reached its {MAX_RDPLMI_SHORTLIST}-candidate shortlist limit.")
    rows.append(candidate)
    project.investigation_state = {**(project.investigation_state or {}), "candidate_shortlist": rows}
    project.updated_at = datetime.now(timezone.utc)
    db.commit()
    return {"created": True, "candidate": candidate, "items": rows, "limit": MAX_RDPLMI_SHORTLIST}


def _save_investigation_state(project: RDPLMIProject, *, stage: str, status: str, detail: str = "") -> None:
    """Persist progress without implying scientific conclusions."""
    state = dict(project.investigation_state or {})
    history = list(state.get("history", []))[-23:]
    history.append({"stage": stage, "status": status, "detail": detail, "updated_at": datetime.now(timezone.utc).isoformat()})
    project.investigation_state = {**state, "current_stage": stage, "status": status, "detail": detail, "history": history}
    project.updated_at = datetime.now(timezone.utc)


def _pubchem_failure_category(error: HTTPException) -> str:
    detail = str(error.detail).casefold()
    if error.status_code == 404:
        return "compound_not_found"
    if error.status_code == 429:
        return "rate_limited"
    if error.status_code == 504 or "timed out" in detail or "timeout" in detail:
        return "provider_timeout"
    if "connection failed" in detail:
        return "connection_failure"
    if "unsupported chemical identity" in detail:
        return "unsupported_chemical_identity_data"
    if "invalid" in detail or "mismatched" in detail or error.status_code == 502:
        return "invalid_provider_response"
    return "invalid_provider_response"


@router.get("/overview")
def rdplmi_overview() -> dict:
    return {
        "name": "RDPLMI",
        "expanded_name": "Rare-Disease Protein-Ligand Mass Interaction",
        "status": "research_intake_persistence_foundation",
        "iks_supported": True,
        "persistent_storage": True,
        "ownership_required": True,
        "workflow": [
            "document the knowledge source and its context",
            "record disease, target, compound, and structure identifiers when available",
            "review evidence quality and limitations",
            "prepare and validate molecular inputs",
            "run docking only when suitable structures and preparation are available",
            "review results against independent evidence",
        ],
        "scientific_guardrails": [
            "Traditional-knowledge documentation is not proof of efficacy.",
            "Docking scores are computational estimates, not measured binding affinity or clinical benefit.",
            "Disease associations, target identities, compound identities, and source claims require independent verification.",
            "Validation and persistence do not launch docking or independently verify scientific claims.",
            "Research records are accessible only to their authenticated owners through these endpoints.",
        ],
    }


def _owned_project(db: Session, project_id: str, user: User) -> RDPLMIProject:
    project = db.get(RDPLMIProject, project_id)
    if project is None or project.user_id != user.id:
        raise HTTPException(status_code=404, detail="RDPLMI project not found")
    return project


@router.get("/projects/{project_id}/shortlist")
def list_project_shortlist(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    project = _owned_project(db, project_id, user)
    return {"items": _shortlist(project), "limit": MAX_RDPLMI_SHORTLIST}


@router.post("/projects/{project_id}/shortlist/coconut")
def add_coconut_candidate(
    project_id: str,
    payload: RDPLMIShortlistCoconut,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    project = _owned_project(db, project_id, user)
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived research projects cannot change their candidate shortlist.")
    path = getattr(get_settings(), "server_coconut_catalog_path", None)
    if path is None:
        raise HTTPException(status_code=503, detail="No read-only COCONUT catalog is configured by the platform operator.")
    try:
        record = get_coconut_catalog_record(path, payload.catalog_record_id)
    except CatalogUnavailable as exc:
        raise HTTPException(status_code=503, detail="The configured COCONUT catalog is unavailable or incompatible; no candidate was saved.") from exc
    if record is None:
        raise HTTPException(status_code=404, detail="That COCONUT record is not present in the configured catalog.")
    candidate = {
        "candidate_id": f"coconut:{record['id']}", "source_kind": "read_only_coconut_catalog",
        "source_record_id": record["id"], "name": record["name"],
        "canonical_smiles": record["canonical_smiles"], "inchikey": record["inchikey"],
        "molecular_formula": record["molecular_formula"], "molecular_weight": record["molecular_weight"],
        "structure_identity_status": "catalog_record_identity_not_revalidated",
        "provider": record["provider"], "provider_record_id": record["provider_record_id"],
        "provider_version": record["provider_version"], "license_id": record["license_id"],
        "commercial_use_source_flag": record["commercial_use"],
        "redistribution_source_flag": record["redistribution_allowed"], "attribution": record["attribution"],
        "catalog_occurrence_count": record["occurrence_count"],
        "provenance": {"retrieval": "exact record selected from configured read-only catalog", "retrieved_at": datetime.now(timezone.utc).isoformat(),
                       "source_provenance": record["provenance"],
                       "source_provenance_truncated": record.get("provenance_truncated", False),
                       "limitations": "Catalog identity does not establish disease relevance, botanical occurrence beyond separately counted source records, biological activity, efficacy, or legal clearance."},
        "review_status": "awaiting_researcher_review",
        "added_at": datetime.now(timezone.utc).isoformat(),
    }
    return _add_shortlist_candidate(project, candidate, db)


@router.post("/projects/{project_id}/shortlist/library-compound")
def add_library_compound_candidate(
    project_id: str,
    payload: RDPLMIShortlistLibraryCompound,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    project = _owned_project(db, project_id, user)
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived research projects cannot change their candidate shortlist.")
    compound = db.execute(select(CompoundRecord).where(
        CompoundRecord.id == payload.compound_record_id, CompoundRecord.user_id == user.id,
    )).scalar_one_or_none()
    if compound is None:
        raise HTTPException(status_code=404, detail="Owned compound record not found.")
    candidate = {
        "candidate_id": f"library:{compound.id}", "source_kind": "owner_compound_library",
        "source_record_id": compound.id, "name": compound.name,
        "canonical_smiles": compound.canonical_smiles, "source": compound.source,
        "source_identifier": compound.source_identifier,
        "structure_identity_status": "owner_library_record_not_independently_revalidated",
        "review_status": "awaiting_researcher_review",
        "provenance": {"limitations": "Saved library identity is preserved as supplied by the owner; disease relevance, activity, efficacy and structural validity are not inferred."},
        "added_at": datetime.now(timezone.utc).isoformat(),
    }
    return _add_shortlist_candidate(project, candidate, db)


@router.post("/projects/{project_id}/shortlist/remove")
def remove_shortlist_candidate(
    project_id: str,
    payload: RDPLMIShortlistRemove,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    project = _owned_project(db, project_id, user)
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived research projects cannot change their candidate shortlist.")
    rows = list(_shortlist(project))
    kept = [row for row in rows if row.get("candidate_id") != payload.candidate_id]
    if len(kept) == len(rows):
        raise HTTPException(status_code=404, detail="Candidate was not found in this project's shortlist.")
    project.investigation_state = {**(project.investigation_state or {}), "candidate_shortlist": kept}
    project.updated_at = datetime.now(timezone.utc)
    db.commit()
    return {"removed": True, "candidate_id": payload.candidate_id, "items": kept, "limit": MAX_RDPLMI_SHORTLIST}


@router.post("/projects/{project_id}/shortlist/review")
def review_shortlist_candidate(
    project_id: str,
    payload: RDPLMIShortlistReview,
    candidate_id: str = Query(min_length=1, max_length=240),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    project = _owned_project(db, project_id, user)
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived research projects cannot change candidate review state.")
    rows = list(_shortlist(project))
    candidate = next((row for row in rows if row.get("candidate_id") == candidate_id), None)
    if candidate is None:
        raise HTTPException(status_code=404, detail="Candidate was not found in this project's shortlist.")
    reviewed = {
        **candidate,
        "review_status": payload.review_status,
        "researcher_review": {
            "review_status": payload.review_status,
            "rationale": payload.rationale,
            "reviewed_by": user.id,
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
            "limitations": "This is a researcher prioritization decision, not evidence of target binding, safety, efficacy, or treatment value.",
        },
    }
    rows = [reviewed if row.get("candidate_id") == candidate_id else row for row in rows]
    project.investigation_state = {**(project.investigation_state or {}), "candidate_shortlist": rows}
    _save_investigation_state(project, stage="candidate_review", status="researcher_reviewed", detail="Candidate prioritization is researcher-entered and does not establish biological or therapeutic validity.")
    db.commit()
    return {"candidate": reviewed, "items": rows, "limit": MAX_RDPLMI_SHORTLIST}


@router.post("/projects/{project_id}/shortlist/target-assignment")
def assign_shortlist_candidate_target(
    project_id: str,
    payload: RDPLMIShortlistTargetAssignment,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    project = _owned_project(db, project_id, user)
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived research projects cannot change candidate follow-up targets.")
    rows = list(_shortlist(project))
    candidate = next((row for row in rows if row.get("candidate_id") == payload.candidate_id), None)
    if candidate is None:
        raise HTTPException(status_code=404, detail="Candidate was not found in this project's shortlist.")
    assignment = None
    if payload.target_id:
        if not project.resolved_disease_identifier:
            raise HTTPException(status_code=409, detail="Confirm a disease identity before assigning a disease-target follow-up.")
        review = (project.investigation_state or {}).get("target_reviews", {}).get(payload.target_id)
        if not isinstance(review, dict) or not review.get("approved_for_structure_review"):
            raise HTTPException(status_code=409, detail="Only an association with saved researcher approval for structure review can be selected as a planned follow-up target.")
        assignment = {
            "target_id": payload.target_id,
            "target_review_run_id": review.get("run_id"),
            "target_classification": review.get("classification"),
            "intervention_direction": review.get("intervention_direction", "unknown"),
            "association_score": review.get("association_score"),
            "assigned_by": user.id,
            "assigned_at": datetime.now(timezone.utc).isoformat(),
            "meaning": "Researcher-selected target for planned computational follow-up; this is not evidence that the compound binds or affects the target.",
        }
    updated_candidate = {**candidate, "planned_target_followup": assignment}
    rows = [updated_candidate if row.get("candidate_id") == payload.candidate_id else row for row in rows]
    project.investigation_state = {**(project.investigation_state or {}), "candidate_shortlist": rows}
    _save_investigation_state(project, stage="candidate_target_followup", status="target_assigned" if assignment else "target_unassigned",
                              detail="A planned target selection is a researcher workflow choice, not compound-target interaction evidence.")
    db.commit()
    return {"candidate": updated_candidate, "items": rows, "limit": MAX_RDPLMI_SHORTLIST}


@router.post("/projects/{project_id}/shortlist/evidence-link")
def link_shortlist_candidate_evidence(
    project_id: str,
    payload: RDPLMIShortlistEvidenceLink,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Attach one owner's source record to a candidate with explicit, checked identity anchors."""
    project = _owned_project(db, project_id, user)
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived research projects cannot change candidate evidence links.")
    if not project.resolved_disease_identifier:
        raise HTTPException(status_code=409, detail="Confirm the disease identity before linking disease-research evidence.")
    rows = list(_shortlist(project))
    candidate = next((item for item in rows if item.get("candidate_id") == payload.candidate_id), None)
    if candidate is None:
        raise HTTPException(status_code=404, detail="Candidate was not found in this project's shortlist.")
    record = db.get(RDPLMIRecord, payload.record_id)
    if record is None or record.user_id != user.id:
        raise HTTPException(status_code=404, detail="RDPLMI evidence record not found.")

    candidate_smiles = str(candidate.get("canonical_smiles") or "").strip()
    record_smiles = str(record.smiles or "").strip()
    candidate_cid = candidate.get("pubchem_cid")
    if not candidate_cid and str(candidate.get("source_identifier") or "").isdigit():
        candidate_cid = int(candidate["source_identifier"])
    structure_anchor = bool(candidate_smiles and record_smiles and candidate_smiles == record_smiles)
    cid_anchor = bool(candidate_cid and record.pubchem_cid and int(candidate_cid) == int(record.pubchem_cid))
    name_anchor = bool(candidate.get("name") and record.compound_name and candidate["name"].strip().casefold() == record.compound_name.strip().casefold())
    identity_conflict = bool(
        (candidate_smiles and record_smiles and not structure_anchor)
        or (candidate_cid and record.pubchem_cid and not cid_anchor)
    )
    if identity_conflict or not (structure_anchor or cid_anchor or name_anchor):
        raise HTTPException(status_code=409, detail="Evidence record has no matching compound identity anchor for this candidate.")
    compound_anchor = "exact_smiles_string" if structure_anchor else "matching_pubchem_cid" if cid_anchor else "exact_name_only_unverified"

    profile = project.resolved_disease_profile if isinstance(project.resolved_disease_profile, dict) else {}
    synonyms = profile.get("synonyms", [])
    if not isinstance(synonyms, list):
        synonyms = []
    disease_names = [profile.get("preferred_name", ""), *synonyms]
    disease_name_anchor = bool(record.rare_disease_name and any(
        record.rare_disease_name.strip().casefold() == str(name).strip().casefold() for name in disease_names if name
    ))
    disease_id_anchor = bool(record.disease_identifier and record.disease_identifier.strip().casefold() == project.resolved_disease_identifier.strip().casefold())
    disease_anchor = disease_id_anchor or disease_name_anchor
    disease_anchor_status = "matching_identifier" if disease_id_anchor else "exact_name_only" if disease_name_anchor else (
        "different_identifier" if record.disease_identifier else "different_name" if record.rare_disease_name else "not_stated_in_record"
    )

    linked_target = None
    if payload.relation_type == "disease_compound_association" and not disease_anchor:
        raise HTTPException(status_code=409, detail="Disease-compound association links require the evidence record to identify this confirmed disease.")
    if payload.relation_type == "compound_target_activity":
        if not payload.target_id:
            raise HTTPException(status_code=422, detail="Select a reviewed disease target for compound-target evidence.")
        state = project.investigation_state if isinstance(project.investigation_state, dict) else {}
        review = (state.get("target_reviews") or {}).get(payload.target_id)
        if not isinstance(review, dict) or not review.get("approved_for_structure_review"):
            raise HTTPException(status_code=409, detail="Compound-target evidence requires researcher approval of the disease target.")
        target_run = db.get(RDPLMIDiscoveryRun, review.get("run_id"))
        if not target_run or target_run.project_id != project.id or target_run.capability != "disease_target_associations":
            raise HTTPException(status_code=409, detail="The saved target association provenance is unavailable.")
        target_match = next((item for item in target_run.results if isinstance(item, dict) and str(item.get("target_id", "")) == payload.target_id), None)
        if not target_match:
            raise HTTPException(status_code=409, detail="The reviewed target is missing from its source association run.")
        gene_match = bool(record.target_gene_symbol and target_match.get("gene_symbol") and record.target_gene_symbol.casefold() == str(target_match["gene_symbol"]).casefold())
        uniprot_match = bool(record.target_uniprot_id and target_match.get("uniprot_id") and record.target_uniprot_id.casefold() == str(target_match["uniprot_id"]).casefold())
        if not (gene_match or uniprot_match):
            raise HTTPException(status_code=409, detail="Compound-target evidence must carry a gene or UniProt identifier matching the approved target.")
        linked_target = {
            "target_id": payload.target_id,
            "gene_symbol": target_match.get("gene_symbol"),
            "uniprot_id": target_match.get("uniprot_id"),
            "target_review_run_id": target_run.id,
            "identity_anchor": "gene_symbol" if gene_match else "uniprot_id",
        }
    elif payload.target_id:
        raise HTTPException(status_code=422, detail="A target can be attached only for compound-target activity evidence.")
    if payload.relation_type == "botanical_occurrence" and not record.botanical_name:
        raise HTTPException(status_code=409, detail="Botanical occurrence evidence requires a botanical identity in the source record.")

    links = candidate.get("evidence_links", [])
    if not isinstance(links, list) or len(links) > 100:
        raise HTTPException(status_code=409, detail="Candidate evidence-link state is incompatible; no changes were made.")
    existing = next((item for item in links if isinstance(item, dict)
                     and item.get("record_id") == record.id
                     and item.get("relation_type") == payload.relation_type
                     and (item.get("target") or {}).get("target_id", "") == payload.target_id), None)
    if existing:
        return {"created": False, "evidence_link": existing, "candidate_id": candidate["candidate_id"]}
    if len(links) >= 100:
        raise HTTPException(status_code=409, detail="This candidate has reached the 100-link evidence limit.")
    link = {
        "link_id": str(uuid.uuid4()),
        "record_id": record.id,
        "relation_type": payload.relation_type,
        "evidence_type": record.evidence_type,
        "source": {"title": record.source_title, "url": record.source_url, "accession_or_doi": record.source_accession_or_doi},
        "evidence_summary": record.evidence_summary,
        "limitations": record.limitations,
        "identity_anchors": {
            "compound": compound_anchor,
            "disease": disease_anchor_status,
        },
        "target": linked_target,
        "researcher_interpretation": payload.researcher_interpretation,
        "status": "attached_unverified_source_claim",
        "attached_by": user.id,
        "attached_at": datetime.now(timezone.utc).isoformat(),
        "limitations_note": "Identity anchors and researcher linkage do not independently verify the source claim, causality, compound activity, treatment value, or efficacy.",
    }
    candidate["evidence_links"] = [*links, link]
    project.investigation_state = {**(project.investigation_state or {}), "candidate_shortlist": rows}
    if not db.execute(select(RDPLMIProjectEvidence).where(
        RDPLMIProjectEvidence.project_id == project.id, RDPLMIProjectEvidence.record_id == record.id,
    )).scalar_one_or_none():
        db.add(RDPLMIProjectEvidence(project_id=project.id, record_id=record.id))
    _save_investigation_state(project, stage="candidate_evidence_link", status="source_attached_for_review",
                              detail="Source evidence is attached to a candidate with explicit identity anchors; the source claim remains unverified.")
    db.commit()
    return {"created": True, "evidence_link": link, "candidate_id": candidate["candidate_id"]}


@router.post("/projects", response_model=RDPLMIProjectOut, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: RDPLMIProjectCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RDPLMIProjectOut:
    project = RDPLMIProject(
        user_id=user.id,
        title=payload.title,
        objective=payload.objective.strip(),
        input_type=payload.input_type,
        input_value=payload.input_value,
        external_data_consent=False,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return RDPLMIProjectOut.model_validate(project)


@router.get("/projects", response_model=list[RDPLMIProjectOut])
def list_projects(
    include_archived: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[RDPLMIProjectOut]:
    statement = select(RDPLMIProject).where(RDPLMIProject.user_id == user.id)
    if not include_archived:
        statement = statement.where(RDPLMIProject.status == "active")
    rows = db.execute(statement.order_by(desc(RDPLMIProject.updated_at), desc(RDPLMIProject.id)).limit(100)).scalars().all()
    return [RDPLMIProjectOut.model_validate(row) for row in rows]


@router.get("/projects/{project_id}", response_model=RDPLMIProjectOut)
def get_project(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RDPLMIProjectOut:
    return RDPLMIProjectOut.model_validate(_owned_project(db, project_id, user))


def _workflow_plan(project: RDPLMIProject, db: Session | None = None) -> dict:
    state = dict(project.investigation_state or {})
    workflow = state.get("workflow", {})
    outputs = workflow.get("verified_outputs", {}) if isinstance(workflow, dict) else {}
    reviews = workflow.get("reviews", {}) if isinstance(workflow, dict) else {}
    approvals = workflow.get("approvals", {}) if isinstance(workflow, dict) else {}
    mode = workflow.get("mode", {"mode": "guided", "approved_operations": [], "max_jobs": 1, "max_runtime_minutes": 30})
    stages = []
    status_by_id = {}
    for stage_id, label, prerequisites, operation_id, approval_required in WORKFLOW_STAGES:
        is_disease_entry = stage_id in {"disease_context", "target_discovery"}
        is_compound_entry = stage_id in {"compound_discovery"}
        if stage_id == "disease_context" and project.input_type not in {"rare_disease", "disease"}:
            entry_reason = "Research began from a non-disease input; this branch is optional."
            base_status = "skipped_with_justification"
        elif stage_id == "compound_discovery" and project.input_type in {"compound_name", "smiles"}:
            entry_reason = "Researcher supplied a compound input; discovery is optional."
            base_status = "skipped_with_justification"
        elif stage_id == "target_discovery" and project.input_type in {"gene_symbol", "protein_name", "uniprot_accession", "pdb_id"}:
            entry_reason = "Researcher supplied a target or structure input; target discovery is optional."
            base_status = "skipped_with_justification"
        else:
            entry_reason = ""
            base_status = "awaiting_input"
        if stage_id in outputs:
            output = outputs[stage_id]
            current = True
            if db is not None and output.get("result_type") == "rdplmi_discovery_run":
                source_run = db.get(RDPLMIDiscoveryRun, output.get("result_id"))
                source_digest = hashlib.sha256(json.dumps({"results": source_run.results, "provenance": source_run.provenance}, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest() if source_run and source_run.project_id == project.id else ""
                current = bool(source_run and source_run.status == "completed" and source_digest == output.get("digest_sha256"))
            elif db is not None and output.get("result_type") in {"screening_campaign", "docking_job", "scientific_execution_job", "candidate_analysis_run"}:
                source, source_info = _workflow_result_record(db, output.get("result_type", ""), output.get("result_id", ""), project.user_id)
                current = bool(source and source_info and source_info["digest"] == output.get("digest_sha256"))
            status_value = "stale_reference" if not current else ("awaiting_scientific_review" if not output.get("reviewed") else "completed_with_verified_outputs")
            reason = output.get("summary", "Output reference attached.")
            if not current:
                reason = "The referenced result changed or is no longer available; attach a current compatible result before review."
        elif base_status == "skipped_with_justification":
            status_value, reason = base_status, entry_reason
        elif reviews.get(stage_id, {}).get("decision") == "skip":
            status_value, reason = "skipped_with_justification", reviews[stage_id].get("rationale", "Researcher skipped this optional branch.")
        else:
            unmet = [dep for dep in prerequisites if status_by_id.get(dep) != "completed_with_verified_outputs" and status_by_id.get(dep) != "skipped_with_justification" and reviews.get(dep, {}).get("decision") != "skip"]
            if unmet:
                status_value, reason = "dependency_blocked", "Prerequisite stages require verified outputs or a justified branch skip: " + ", ".join(unmet)
            elif approval_required and approvals.get(stage_id) != "approve":
                status_value, reason = "awaiting_researcher_approval", "Researcher approval is required before this consequential stage."
            elif not prerequisites or all(status_by_id.get(dep) in {"completed_with_verified_outputs", "skipped_with_justification"} for dep in prerequisites):
                status_value, reason = "ready_for_execution", "Inputs and workflow dependencies are structurally ready; operation capability and resources must be checked at submission."
            else:
                status_value, reason = "awaiting_input", "Required scientific input is not yet attached."
        stages.append({
            "id": stage_id, "label": label, "prerequisites": prerequisites,
            "operation_id": operation_id, "operation_route": WORKFLOW_OPERATIONS.get(operation_id),
            "eligible_discovery_capabilities": sorted(WORKFLOW_DISCOVERY_CAPABILITIES.get(stage_id, set())),
            "approval_required": approval_required, "status": status_value,
            "reason": reason, "output_reference": outputs.get(stage_id),
            "review": reviews.get(stage_id),
        })
        status_by_id[stage_id] = status_value
    return {
        "project_id": project.id, "mode": mode, "stages": stages,
        "status_vocabulary": ["not_started", "awaiting_input", "awaiting_researcher_approval", "ready_for_execution", "queued", "running", "completed_with_verified_outputs", "awaiting_scientific_review", "stale_reference", "failed", "dependency_blocked", "security_blocked", "resource_blocked", "skipped_with_justification"],
        "guardrails": [
            "A record or provider response alone does not complete a stage.",
            "Outputs must reference actual operation results and be reviewed before downstream use.",
            "Automated mode is limited to explicitly approved operation IDs and pauses at consequential review stages.",
            "No scientific engine is submitted by plan retrieval or approval changes.",
        ],
    }


@router.get("/projects/{project_id}/workflow")
def get_project_workflow(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    return _workflow_plan(_owned_project(db, project_id, user), db)


@router.put("/projects/{project_id}/workflow/mode")
def set_project_workflow_mode(
    project_id: str,
    payload: RDPLMIWorkflowModeUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    project = _owned_project(db, project_id, user)
    if payload.mode == "automated" and not payload.approved_operations:
        raise HTTPException(status_code=422, detail="Automated mode requires explicit operation approvals.")
    valid_operations = {row[3] for row in WORKFLOW_STAGES}
    if any(operation not in valid_operations for operation in payload.approved_operations):
        raise HTTPException(status_code=422, detail="An approved operation is not part of the RDPLMI workflow.")
    state = dict(project.investigation_state or {})
    workflow = dict(state.get("workflow", {}))
    workflow["mode"] = payload.model_dump()
    state["workflow"] = workflow
    project.investigation_state = state
    project.updated_at = datetime.now(timezone.utc)
    db.commit()
    return _workflow_plan(project, db)


@router.post("/projects/{project_id}/workflow/stages/{stage_id}/review")
def review_project_workflow_stage(
    project_id: str,
    stage_id: str,
    payload: RDPLMIStageReview,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    project = _owned_project(db, project_id, user)
    if stage_id not in {row[0] for row in WORKFLOW_STAGES}:
        raise HTTPException(status_code=404, detail="RDPLMI workflow stage not found.")
    if payload.decision == "approve":
        stage = next(item for item in _workflow_plan(project, db)["stages"] if item["id"] == stage_id)
        if stage["status"] == "stale_reference":
            raise HTTPException(status_code=409, detail="The referenced result is stale; attach a current compatible result before approving this stage.")
    state = dict(project.investigation_state or {})
    workflow = dict(state.get("workflow", {}))
    reviews = dict(workflow.get("reviews", {}))
    reviews[stage_id] = {"decision": payload.decision, "rationale": payload.rationale.strip(), "reviewed_at": datetime.now(timezone.utc).isoformat(), "reviewer_id": user.id}
    workflow["reviews"] = reviews
    outputs = dict(workflow.get("verified_outputs", {}))
    if stage_id in outputs and payload.decision == "approve":
        outputs[stage_id] = {**outputs[stage_id], "reviewed": True, "reviewed_at": reviews[stage_id]["reviewed_at"], "reviewer_id": user.id, "review_rationale": payload.rationale.strip()}
        workflow["verified_outputs"] = outputs
    approvals = dict(workflow.get("approvals", {}))
    if payload.decision == "approve":
        approvals[stage_id] = "approve"
    else:
        approvals.pop(stage_id, None)
    workflow["approvals"] = approvals
    state["workflow"] = workflow
    project.investigation_state = state
    project.updated_at = datetime.now(timezone.utc)
    db.commit()
    return _workflow_plan(project, db)


@router.post("/projects/{project_id}/workflow/stages/{stage_id}/discovery-output")
def attach_project_workflow_discovery_output(
    project_id: str,
    stage_id: str,
    payload: RDPLMIWorkflowDiscoveryOutput,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    project = _owned_project(db, project_id, user)
    allowed = WORKFLOW_DISCOVERY_CAPABILITIES.get(stage_id)
    if not allowed:
        raise HTTPException(status_code=422, detail="This workflow stage does not accept discovery-run outputs.")
    stage_state = next(item for item in _workflow_plan(project, db)["stages"] if item["id"] == stage_id)
    if stage_state["status"] not in {"ready_for_execution", "stale_reference"}:
        raise HTTPException(status_code=409, detail=f"Workflow stage is {stage_state['status']}; satisfy prerequisites and approve it before attaching an operation result.")
    run = db.get(RDPLMIDiscoveryRun, payload.discovery_run_id)
    if run is None or run.project_id != project.id:
        raise HTTPException(status_code=404, detail="Project discovery result not found.")
    if run.status != "completed" or run.capability not in allowed:
        raise HTTPException(status_code=409, detail="The result is incomplete or scientifically incompatible with this workflow stage.")
    output_digest = hashlib.sha256(json.dumps({"results": run.results, "provenance": run.provenance}, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    state = dict(project.investigation_state or {})
    workflow = dict(state.get("workflow", {}))
    outputs = dict(workflow.get("verified_outputs", {}))
    outputs[stage_id] = {
        "result_type": "rdplmi_discovery_run", "result_id": run.id,
        "capability": run.capability, "provider": run.provider,
        "result_count": run.result_count, "digest_sha256": output_digest,
        "attached_at": datetime.now(timezone.utc).isoformat(), "reviewed": False,
        "summary": f"Attached {run.result_count} returned records from {run.provider}; awaiting researcher review.",
    }
    workflow["verified_outputs"] = outputs
    state["workflow"] = workflow
    project.investigation_state = state
    project.updated_at = datetime.now(timezone.utc)
    db.commit()
    return _workflow_plan(project, db)


@router.post("/projects/{project_id}/workflow/stages/{stage_id}/result")
def attach_project_workflow_result(
    project_id: str,
    stage_id: str,
    payload: RDPLMIWorkflowResultOutput,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Attach a completed owner-scoped result from an existing scientific workspace."""
    project = _owned_project(db, project_id, user)
    compatible = WORKFLOW_RESULT_COMPATIBILITY.get(stage_id, {})
    expected_operation = compatible.get(payload.result_type)
    if expected_operation is None:
        raise HTTPException(status_code=422, detail="This result type is not compatible with the selected workflow stage.")
    stage_state = next(item for item in _workflow_plan(project, db)["stages"] if item["id"] == stage_id)
    if stage_state["status"] not in {"ready_for_execution", "stale_reference"}:
        raise HTTPException(status_code=409, detail=f"Workflow stage is {stage_state['status']}; satisfy prerequisites and approve it before attaching an operation result.")
    row, info = _workflow_result_record(db, payload.result_type, payload.result_id, user.id)
    if row is None or info is None:
        raise HTTPException(status_code=404, detail="A completed result owned by this researcher was not found.")
    if payload.result_type == "docking_job":
        actual_operation = "molecular_docking"
    elif payload.result_type == "screening_campaign":
        actual_operation = "virtual_screening"
    elif payload.result_type == "scientific_execution_job":
        actual_operation = row.operation
    else:
        actual_operation = row.stage
    if actual_operation != expected_operation:
        raise HTTPException(status_code=409, detail="The completed result belongs to a different scientific operation.")
    summary = f"Attached a completed {payload.result_type.replace('_', ' ')} result; awaiting researcher review."
    state = dict(project.investigation_state or {})
    workflow = dict(state.get("workflow", {}))
    outputs = dict(workflow.get("verified_outputs", {}))
    outputs[stage_id] = {
        "result_type": payload.result_type, "result_id": payload.result_id,
        "digest_sha256": info["digest"], "attached_at": datetime.now(timezone.utc).isoformat(),
        "reviewed": False, "summary": summary,
    }
    workflow["verified_outputs"] = outputs
    state["workflow"] = workflow
    project.investigation_state = state
    project.updated_at = datetime.now(timezone.utc)
    db.commit()
    return _workflow_plan(project, db)


@router.patch("/projects/{project_id}", response_model=RDPLMIProjectOut)
def update_project(
    project_id: str,
    payload: RDPLMIProjectUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RDPLMIProjectOut:
    project = _owned_project(db, project_id, user)
    for key, value in payload.model_dump(exclude_unset=True, exclude_none=True).items():
        setattr(project, key, value.strip() if isinstance(value, str) else value)
    project.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(project)
    return RDPLMIProjectOut.model_validate(project)


@router.post("/projects/{project_id}/archive", response_model=RDPLMIProjectOut)
def archive_project(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RDPLMIProjectOut:
    project = _owned_project(db, project_id, user)
    project.status = "archived"
    project.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(project)
    return RDPLMIProjectOut.model_validate(project)


@router.put("/projects/{project_id}/external-data-consent", response_model=RDPLMIProjectOut)
def set_project_consent(
    project_id: str,
    payload: RDPLMIConsentUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RDPLMIProjectOut:
    project = _owned_project(db, project_id, user)
    project.external_data_consent = payload.consented
    project.external_data_consent_at = datetime.now(timezone.utc) if payload.consented else None
    project.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(project)
    return RDPLMIProjectOut.model_validate(project)


@router.post("/projects/{project_id}/literature-search", response_model=RDPLMIDiscoveryRunOut)
def search_project_literature(
    project_id: str,
    payload: RDPLMILiteratureSearch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RDPLMIDiscoveryRunOut:
    project = _owned_project(db, project_id, user)
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived research projects cannot start new searches.")
    if not project.external_data_consent:
        raise HTTPException(status_code=403, detail="Enable this project's external-data consent before searching PubMed.")
    try:
        results = search_pubmed(payload.query, limit=payload.limit)
        run_status = "completed" if results else "empty"
        provenance = {
            "query": payload.query,
            "limit": payload.limit,
            "provider": "PubMed",
            "full_text_ingested": False,
            "interpretation": "Literature search matches only; not entity resolution or proof of an association.",
        }
    except (requests.RequestException, RuntimeError, ValueError):
        results = []
        run_status = "failed"
        provenance = {
            "query": payload.query,
            "limit": payload.limit,
            "provider": "PubMed",
            "failure": "Provider request failed or returned an unsupported response.",
            "full_text_ingested": False,
        }
    run = RDPLMIDiscoveryRun(
        project_id=project.id,
        provider="PubMed",
        capability="literature_search",
        query=payload.query,
        status=run_status,
        result_count=len(results),
        results=results,
        provenance=provenance,
        retrieved_at=datetime.now(timezone.utc),
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return RDPLMIDiscoveryRunOut.model_validate(run)


@router.post("/projects/{project_id}/disease-resolution", response_model=RDPLMIDiscoveryRunOut)
def resolve_project_disease(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RDPLMIDiscoveryRunOut:
    project = _owned_project(db, project_id, user)
    if project.input_type not in {"rare_disease", "disease"}:
        raise HTTPException(status_code=409, detail="MONDO disease lookup is available only for disease-type projects. Change the project input type first.")
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived research projects cannot start new searches.")
    if not project.external_data_consent:
        raise HTTPException(status_code=403, detail="Enable this project's external-data consent before searching MONDO.")
    try:
        response = search_mondo_diseases(project.input_value)
        results = response["results"]
        run_status = "completed" if results else "empty"
        provenance = {
            "provider": response["provider"],
            "ontology": response["ontology"],
            "retrieval_method": response["retrieval_method"],
            "limitations": response["limitations"],
            "ambiguous": response["ambiguous"],
            "full_text_ingested": False,
        }
    except OntologyProviderError:
        results = []
        run_status = "failed"
        provenance = {
            "provider": "EMBL-EBI Ontology Lookup Service",
            "ontology": "MONDO",
            "failure": "Ontology provider request failed or returned an unsupported response.",
            "full_text_ingested": False,
        }
    run = RDPLMIDiscoveryRun(
        project_id=project.id,
        provider="OLS4/MONDO",
        capability="disease_resolution",
        query=project.input_value,
        status=run_status,
        result_count=len(results),
        results=results,
        provenance=provenance,
        retrieved_at=datetime.now(timezone.utc),
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return RDPLMIDiscoveryRunOut.model_validate(run)


@router.post("/projects/{project_id}/initiate-investigation")
def initiate_project_investigation(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Start a bounded, consent-gated discovery step and persist provenance."""
    project = _owned_project(db, project_id, user)
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived research projects cannot start an investigation.")
    if not project.external_data_consent and project.input_type != "smiles":
        raise HTTPException(status_code=403, detail="Enable this project's external-data consent before initiating provider searches.")

    if project.input_type == "smiles":
        state = dict(project.investigation_state or {})
        existing_profile = state.get("resolved_compound_profile") or {}
        if existing_profile.get("input_type") == "smiles" and existing_profile.get("canonical_isomeric_smiles"):
            return {
                "project_id": project.id,
                "status": "completed",
                "stages": [{"stage": "confirmed_compound_identity", "status": "completed"}],
                "next_action": "Review molecular preparation and property analysis as separate scientific steps.",
                "scientific_limitations": ["Local structure parsing does not establish material identity, purity, biological activity, or efficacy."],
            }
        identity_engine = "RDKit (local)"
        identity_version = None
        identity_result = None
        try:
            from rdkit import Chem, rdBase
            from rdkit.Chem import rdMolDescriptors

            molecule = Chem.MolFromSmiles(project.input_value)
            if molecule is None:
                raise ValueError("The supplied SMILES string is not a valid chemical structure.")
            canonical_smiles = Chem.MolToSmiles(molecule, canonical=True, isomericSmiles=True)
            formula = rdMolDescriptors.CalcMolFormula(molecule)
            molecular_weight = round(float(rdMolDescriptors._CalcMolWt(molecule)), 3)
            stereochemistry_present = any(atom.HasProp("_CIPCode") for atom in molecule.GetAtoms())
            identity_version = rdBase.rdkitVersion
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception:
            # Keep RDKit as the preferred identity adapter, but allow the already
            # integrated Open Babel CLI to serve this independent identity task
            # when Windows blocks RDKit native modules. This does not enable any
            # RDKit-only descriptors, fingerprints, or conformer operations.
            try:
                identity_result = analyze_smiles_identity(project.input_value)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            except OpenBabelIdentityError as exc:
                raise HTTPException(
                    status_code=503,
                    detail="No configured local chemical identity engine is executable; no external provider request was made.",
                ) from exc
            identity_engine = identity_result["method"]["software"]
            identity_version = identity_engine
            canonical_smiles = identity_result["canonical_smiles"]
            formula = identity_result["formula"]
            molecular_weight = identity_result["molecular_weight_g_mol"]
            stereochemistry_present = "@" in canonical_smiles

        run = db.execute(
            select(RDPLMIDiscoveryRun)
            .where(
                RDPLMIDiscoveryRun.project_id == project.id,
                RDPLMIDiscoveryRun.capability == "smiles_identity_resolution",
                RDPLMIDiscoveryRun.query == project.input_value,
                RDPLMIDiscoveryRun.status == "completed",
            )
            .order_by(desc(RDPLMIDiscoveryRun.retrieved_at))
            .limit(1)
        ).scalar_one_or_none()
        if run is None:
            run = RDPLMIDiscoveryRun(
                project_id=project.id,
                provider=identity_engine,
                capability="smiles_identity_resolution",
                query=project.input_value,
                status="completed",
                result_count=1,
                results=[{
                    "canonical_isomeric_smiles": canonical_smiles,
                    "molecular_formula": formula,
                    "molecular_weight": molecular_weight,
                    "inchikey": identity_result.get("inchikey") if identity_result else None,
                    "stereochemistry_present": stereochemistry_present,
                    "requires_researcher_confirmation": True,
                    "limitations": "Local syntax and identity normalization only; any encoded stereochemistry is reported from the selected engine representation and is not a stereochemical quality assessment; sample identity, purity, activity, and efficacy are not verified.",
                }],
                provenance={
                    "provider": f"{identity_engine} local identity calculation",
                    "identity_engine": identity_engine,
                    "software_version": identity_version,
                    "identity_method": identity_result["method"] if identity_result else "RDKit stereochemical canonicalization and formula/mass descriptors",
                    "external_data_transmitted": False,
                    "retrieval_method": "Canonical isomeric SMILES, molecular formula, and molecular weight from the submitted SMILES input.",
                },
                retrieved_at=datetime.now(timezone.utc),
            )
            db.add(run)
        _save_investigation_state(
            project,
            stage="smiles_identity_confirmation",
            status="awaiting_identity_confirmation",
            detail="Review the locally normalized isomeric structure before continuing; no provider search or modeling was started.",
        )
        db.commit()
        db.refresh(run)
        return {
            "project_id": project.id,
            "status": "awaiting_identity_confirmation",
            "stages": [{"stage": "smiles_identity_resolution", "status": "completed", "run_id": run.id}],
            "next_action": "Review the canonical isomeric structure and confirm that it represents the intended compound.",
            "scientific_limitations": [
                "Local parsing is not external identity verification.",
                "No provider search, molecular preparation, docking, or disease association was started.",
                "Stereochemistry not encoded in the input cannot be inferred.",
            ],
        }

    if project.input_type in {"rare_disease", "disease"}:
        if project.resolved_disease_identifier:
            state = dict(project.investigation_state or {})
            if state.get("current_stage") == "target_and_literature_discovery" and state.get("status") == "awaiting_researcher_review":
                return {
                    "project_id": project.id,
                    "status": "awaiting_researcher_review",
                    "stages": state.get("completed_stages", []),
                    "next_action": "Review the saved disease-target associations and source-linked literature; no structure or docking action has been started.",
                    "scientific_limitations": [
                        "Association scores do not establish causality, druggability, beneficial intervention direction, or therapeutic success.",
                        "Structure suitability and binding-site review remain explicit scientific gates.",
                    ],
                }
            target_run = discover_project_targets(project_id, db, user)
            project = _owned_project(db, project_id, user)
            disease_name = (project.resolved_disease_profile or {}).get("preferred_name") or project.input_value
            literature_run = search_project_literature(
                project_id,
                RDPLMILiteratureSearch(query=disease_name[:300], limit=10),
                db,
                user,
            )
            project = _owned_project(db, project_id, user)
            completed_stages = [
                {"stage": "disease_target_associations", "status": target_run.status, "run_id": target_run.id},
                {"stage": "disease_literature_search", "status": literature_run.status, "run_id": literature_run.id},
            ]
            _save_investigation_state(
                project,
                stage="target_and_literature_discovery",
                status="awaiting_researcher_review",
                detail="Saved association and literature evidence requires researcher review; no target intervention direction, structure suitability, or docking action is inferred.",
            )
            project.investigation_state = {**project.investigation_state, "completed_stages": completed_stages}
            db.commit()
            return {
                "project_id": project.id,
                "status": "awaiting_researcher_review",
                "stages": completed_stages,
                "next_action": "Review disease-target associations and literature, then classify each target and state a supported intervention direction.",
                "scientific_limitations": [
                    "Open Targets aggregate association scores are not probabilities of therapeutic success or target suitability.",
                    "Associated genes can be causal, downstream, biomarkers, or propagated associations; classify evidence before target selection.",
                    "No structure retrieval, molecular preparation, docking, or screening was started.",
                ],
            }
        run = resolve_project_disease(project_id, db, user)
        if run.status == "failed":
            state = "unavailable"
            next_action = "Retry disease identity lookup when the provider is available."
        elif run.status == "empty":
            state = "partially_completed"
            next_action = "Review the query or use Advanced Evidence Entry; no disease identity was inferred."
        else:
            state = "awaiting_identity_confirmation"
            next_action = "Review source-linked candidates and select the correct disease before continuing."
        project = _owned_project(db, project_id, user)
        _save_investigation_state(project, stage="disease_identity_resolution", status=state, detail=next_action)
        db.commit()
        return {
            "project_id": project.id,
            "status": state,
            "stages": [{"stage": "disease_identity_resolution", "status": run.status, "run_id": run.id}],
            "next_action": next_action,
            "scientific_limitations": [
                "Disease candidates are not confirmed until selected by the researcher.",
                "This step does not infer genes, targets, mechanisms, treatments, or efficacy.",
                "No AI request or computational job was started.",
            ],
        }

    if project.input_type not in {
        "gene_symbol", "protein_name", "uniprot_accession", "pdb_id", "compound_name", "botanical_name",
    }:
        raise HTTPException(
            status_code=409,
            detail="Automated provider discovery is not implemented for this input type. Use a verified text identifier or Advanced Evidence Entry.",
        )
    if not 2 <= len(project.input_value.strip()) <= 300:
        raise HTTPException(status_code=422, detail="Provider literature search terms must contain 2 to 300 characters.")

    compound_run = None
    if project.input_type == "compound_name":
        compound_run = discover_project_compound(project_id, db, user)
        project = _owned_project(db, project_id, user)
    run = search_project_literature(
        project_id, RDPLMILiteratureSearch(query=project.input_value, limit=10), db, user,
    )
    project = _owned_project(db, project_id, user)
    if project.input_type == "compound_name":
        complete = run.status == "completed" and compound_run.status == "completed"
        stage_status = "awaiting_identity_confirmation" if compound_run.status == "completed" else "partial"
        detail = "Review PubChem identity and PubMed records separately; confirm stereochemistry and source relevance before modeling."
        stages = [
            {"stage": "compound_identity_resolution", "status": compound_run.status, "run_id": compound_run.id},
            {"stage": "compound_literature_search", "status": run.status, "run_id": run.id},
        ]
        state_status = stage_status if complete else "partial"
    else:
        stage = "compound_identity_and_literature" if project.input_type in {"smiles", "botanical_name"} else "identifier_literature"
        detail = "Review retrieved records; literature matches do not establish mechanism or efficacy."
        stages = [{"stage": stage, "status": run.status, "run_id": run.id}]
        state_status = "completed" if run.status == "completed" else "partial"
    _save_investigation_state(project, stage=stages[-1]["stage"], status=state_status, detail=detail)
    db.commit()
    return {
        "project_id": project.id,
        "status": state_status if state_status == "awaiting_identity_confirmation" else "completed" if state_status == "completed" else "partially_completed",
        "stages": stages,
        "next_action": "Review source-linked compound identity and literature; no disease relationship was inferred." if project.input_type == "compound_name" else "Review source-linked literature matches; no disease relationship was inferred.",
        "scientific_limitations": [
            "Literature matches are not proof of an entity association or therapeutic effect.",
            "No AI request or computational job was started.",
        ],
    }


def _analysis_reference_snapshot(run: CandidateAnalysisRun) -> dict:
    result = run.result_json if isinstance(run.result_json, dict) else {}
    canonical = json.dumps(result, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return {
        "run_id": run.id,
        "stage": run.stage,
        "title": run.title,
        "created_at": run.created_at.isoformat(),
        "result_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "candidate_count": result.get("candidate_count", 0),
        "measurements_received": result.get("measurements_received", 0),
        "review_status": "requires_researcher_review",
        "stage_completion": False,
    }


@router.post("/projects/{project_id}/assay-analyses/{run_id}", status_code=status.HTTP_201_CREATED)
def link_project_assay_analysis(
    project_id: str,
    run_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Link an owner-owned analysis by reference; never copy it or complete a stage."""
    project = _owned_project(db, project_id, user)
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived research projects cannot accept new analysis references.")
    run = db.get(CandidateAnalysisRun, run_id)
    if run is None or run.user_id != user.id:
        raise HTTPException(status_code=404, detail="Assay analysis not found.")
    result = run.result_json if isinstance(run.result_json, dict) else {}
    if not isinstance(result.get("groups"), list) or not result.get("groups"):
        raise HTTPException(status_code=409, detail="Only completed assay analyses with scientific result groups can be linked.")
    state = dict(project.investigation_state or {})
    references = state.get("assay_analysis_references")
    references = [item for item in references if isinstance(item, dict)] if isinstance(references, list) else []
    existing = next((item for item in references if item.get("run_id") == run.id), None)
    if existing:
        return {"created": False, "project_id": project.id, "reference": existing}
    if len(references) >= 100:
        raise HTTPException(status_code=409, detail="This project has reached its 100-analysis-reference limit.")
    reference = _analysis_reference_snapshot(run)
    reference["linked_at"] = datetime.now(timezone.utc).isoformat()
    references.append(reference)
    state["assay_analysis_references"] = references
    project.investigation_state = state
    db.commit()
    return {"created": True, "project_id": project.id, "reference": reference}


@router.get("/projects/{project_id}/assay-analyses")
def list_project_assay_analyses(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Resolve linked analysis references for researcher review and detect stale sources."""
    project = _owned_project(db, project_id, user)
    state = project.investigation_state if isinstance(project.investigation_state, dict) else {}
    references = state.get("assay_analysis_references")
    references = [item for item in references if isinstance(item, dict)] if isinstance(references, list) else []
    resolved = []
    for reference in references:
        run = db.get(CandidateAnalysisRun, reference.get("run_id"))
        if run is None or run.user_id != user.id:
            resolved.append({"reference": reference, "stale_source": True, "analysis": None})
            continue
        current = _analysis_reference_snapshot(run)
        stale = current["result_sha256"] != reference.get("result_sha256")
        resolved.append({"reference": reference, "stale_source": stale,
                         "analysis": None if stale else {"id": run.id, "stage": run.stage, "title": run.title,
                             "input": run.input_json, "result": run.result_json, "created_at": run.created_at.isoformat()}})
    return {"project_id": project.id, "items": resolved,
            "limitations": ["Linked assay analyses remain canonical in Drug Discovery.",
                            "References require researcher interpretation and do not complete RDPLMI stages."]}


@router.put("/projects/{project_id}/disease-profile", response_model=RDPLMIProjectOut)
def select_project_disease(
    project_id: str,
    payload: RDPLMISelectDisease,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RDPLMIProjectOut:
    project = _owned_project(db, project_id, user)
    if project.input_type not in {"rare_disease", "disease"}:
        raise HTTPException(status_code=409, detail="A disease profile can only be selected for a disease-type project.")
    candidate = db.execute(
        select(RDPLMIDiscoveryRun).where(
            RDPLMIDiscoveryRun.project_id == project.id,
            RDPLMIDiscoveryRun.capability == "disease_resolution",
            RDPLMIDiscoveryRun.provider == "OLS4/MONDO",
            RDPLMIDiscoveryRun.status == "completed",
        ).order_by(desc(RDPLMIDiscoveryRun.retrieved_at)).limit(20)
    ).scalars().all()
    selected = next(
        (item for run in candidate for item in run.results if isinstance(item, dict) and item.get("obo_id") == payload.identifier),
        None,
    )
    if selected is None:
        raise HTTPException(status_code=404, detail="Disease candidate was not found in this project's saved MONDO search results.")
    project.resolved_disease_identifier = selected["obo_id"]
    project.resolved_disease_profile = {
        "preferred_name": selected["label"],
        "identifier": selected["obo_id"],
        "ontology": "MONDO",
        "synonyms": selected.get("synonyms", []),
        "description": selected.get("description", ""),
        "source_url": selected["source_url"],
        "retrieved_at": next((run.retrieved_at.isoformat() for run in candidate if any(isinstance(item, dict) and item.get("obo_id") == payload.identifier for item in run.results)), None),
        "confirmation": "Researcher-selected ontology candidate; disease-gene associations and mechanisms are not implied.",
    }
    _save_investigation_state(project, stage="confirmed_disease_identity", status="completed", detail="Researcher confirmed ontology identity; disease mechanisms and targets remain unreviewed.")
    project.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(project)
    return RDPLMIProjectOut.model_validate(project)


@router.post("/projects/{project_id}/target-discovery", response_model=RDPLMIDiscoveryRunOut)
def discover_project_targets(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RDPLMIDiscoveryRunOut:
    """Retrieve and persist Open Targets associations for a confirmed disease."""
    project = _owned_project(db, project_id, user)
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived research projects cannot start new searches.")
    if not project.external_data_consent:
        raise HTTPException(status_code=403, detail="Enable this project's external-data consent before searching Open Targets.")
    if project.input_type not in {"rare_disease", "disease"} or not project.resolved_disease_identifier:
        raise HTTPException(status_code=409, detail="Select and confirm a disease identity before retrieving disease-target associations.")

    try:
        response = search_disease_targets(project.resolved_disease_identifier)
        results = response["results"]
        run_status = "completed" if results else "empty"
        provenance = {
            "provider": response["provider"],
            "disease_id": response["disease_id"],
            "disease_name": response["disease_name"],
            "query": "confirmed MONDO disease identifier",
            "retrieval_method": "Open Targets Platform GraphQL disease.associatedTargets; maximum 10 rows",
            "data_version": "not exposed in the response",
            "limitations": response["limitations"],
            "full_text_ingested": False,
            "interpretation": "Association evidence is not causal confirmation, target suitability, or therapeutic efficacy.",
        }
    except OpenTargetsProviderError:
        results = []
        run_status = "failed"
        provenance = {
            "provider": "Open Targets Platform",
            "query": "confirmed MONDO disease identifier",
            "failure": "Provider request failed or returned an unsupported response.",
            "full_text_ingested": False,
        }
    run = RDPLMIDiscoveryRun(
        project_id=project.id,
        provider="Open Targets",
        capability="disease_target_associations",
        query=project.resolved_disease_identifier,
        status=run_status,
        result_count=len(results),
        results=results,
        provenance=provenance,
        retrieved_at=datetime.now(timezone.utc),
    )
    db.add(run)
    _save_investigation_state(project, stage="target_association_review", status="awaiting_researcher_review", detail="Retrieved associations are not causal confirmation or therapeutic recommendations.")
    db.commit()
    db.refresh(run)
    return RDPLMIDiscoveryRunOut.model_validate(run)


@router.post("/projects/{project_id}/target-structures", response_model=RDPLMIDiscoveryRunOut)
def discover_project_target_structures(
    project_id: str,
    target_id: str = Query(min_length=1, max_length=120),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RDPLMIDiscoveryRunOut:
    project = _owned_project(db, project_id, user)
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived research projects cannot start structure searches.")
    if not project.external_data_consent:
        raise HTTPException(status_code=403, detail="Enable this project's external-data consent before searching UniProtKB or RCSB PDB.")
    if not project.resolved_disease_identifier:
        raise HTTPException(status_code=409, detail="Confirm a disease identity before searching for target structures.")
    review = (project.investigation_state or {}).get("target_reviews", {}).get(target_id)
    if not isinstance(review, dict) or not review.get("approved_for_structure_review"):
        raise HTTPException(status_code=409, detail="Save researcher approval for structure suitability review before searching target structures.")
    target_run = db.get(RDPLMIDiscoveryRun, review.get("run_id"))
    if not target_run or target_run.project_id != project.id or target_run.capability != "disease_target_associations":
        raise HTTPException(status_code=409, detail="The saved target review does not link to a valid project association run.")
    target = next((row for row in target_run.results if isinstance(row, dict) and row.get("target_id") == target_id), None)
    if not target or not target.get("gene_symbol"):
        raise HTTPException(status_code=409, detail="The reviewed association has no validated gene symbol for protein mapping.")

    response = target_protein_structure_search(target["gene_symbol"], target.get("target_name") or target["gene_symbol"])
    results = []
    for provider_id, mapping_kind in (("uniprot", "uniprot_protein_candidate"), ("rcsb_pdb", "pdb_structure_candidate")):
        provider = response["providers"][provider_id]
        for record in provider.get("records", [])[:10]:
            results.append({**record, "mapping_kind": mapping_kind, "target_id": target_id,
                            "requires_researcher_chain_review": mapping_kind == "pdb_structure_candidate"})
    states = [response["providers"][key]["state"] for key in ("uniprot", "rcsb_pdb")]
    run_status = "completed" if results else "failed" if all(state == "unavailable" for state in states) else "empty"
    run = RDPLMIDiscoveryRun(
        project_id=project.id, provider="UniProtKB and RCSB PDB", capability="target_structure_candidates",
        query=target["gene_symbol"], status=run_status, result_count=len(results), results=results,
        provenance={"target_id": target_id, "gene_symbol": target["gene_symbol"], "target_review_run_id": target_run.id,
                    "queries": response["queries"], "provider_states": states,
                    "retrieval_method": "UniProtKB exact gene search (human) and bounded RCSB PDB text search; at most 10 records per provider",
                    "retrieved_at": datetime.now(timezone.utc).isoformat(), "full_text_ingested": False,
                    "limitations": response["limitations"]},
        retrieved_at=datetime.now(timezone.utc),
    )
    db.add(run)
    _save_investigation_state(project, stage="target_protein_structure_mapping", status="awaiting_researcher_structure_review",
                              detail="Protein and PDB records are candidates; gene-to-protein mapping and structure-chain suitability require researcher verification.")
    db.commit()
    db.refresh(run)
    return RDPLMIDiscoveryRunOut.model_validate(run)


@router.post("/projects/{project_id}/target-structures/select")
def select_project_structure_candidate(
    project_id: str,
    payload: RDPLMISelectStructureCandidate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    project = _owned_project(db, project_id, user)
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived research projects cannot change target structure selection.")
    review = (project.investigation_state or {}).get("target_reviews", {}).get(payload.target_id)
    if not project.resolved_disease_identifier or not isinstance(review, dict) or not review.get("approved_for_structure_review"):
        raise HTTPException(status_code=409, detail="Select a disease and approve the target for structure review first.")
    run = db.get(RDPLMIDiscoveryRun, payload.run_id)
    if not run or run.project_id != project.id or run.capability != "target_structure_candidates":
        raise HTTPException(status_code=404, detail="Target structure candidate run was not found in this project.")
    selected = next((row for row in run.results if isinstance(row, dict)
                     and row.get("mapping_kind") == "pdb_structure_candidate"
                     and row.get("target_id") == payload.target_id
                     and str(row.get("source_identifier", "")).upper() == payload.pdb_id), None)
    if selected is None:
        raise HTTPException(status_code=404, detail="PDB identifier was not returned for this target in the selected project run.")
    state = dict(project.investigation_state or {})
    structures = dict(state.get("selected_target_structures", {}))
    structures[payload.target_id] = {
        "pdb_id": payload.pdb_id, "run_id": run.id,
        "source_url": selected.get("url"), "selected_by": user.id,
        "selected_at": datetime.now(timezone.utc).isoformat(),
        "status": "candidate_selected_chain_and_quality_review_required",
        "limitations": "Selection records researcher interest only. Verify target-chain identity, sequence coverage, mutations, construct, resolution, ligands and experimental context before preparation.",
    }
    project.investigation_state = {**state, "selected_target_structures": structures}
    _save_investigation_state(project, stage="protein_structure_review", status="structure_candidate_selected",
                              detail="Selected PDB candidate remains unverified until chain, sequence and structure quality are reviewed.")
    db.commit()
    return {"project_id": project.id, "target_id": payload.target_id, "selected_structure": structures[payload.target_id]}


@router.post("/projects/{project_id}/target-review")
def review_project_target(
    project_id: str,
    payload: RDPLMITargetReview,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Persist an explicit, owner-scoped researcher classification for an association."""
    project = _owned_project(db, project_id, user)
    run = db.get(RDPLMIDiscoveryRun, payload.run_id)
    if not run or run.project_id != project.id or run.capability != "disease_target_associations":
        raise HTTPException(status_code=404, detail="Target association run was not found in this project.")
    match = next((row for row in run.results if isinstance(row, dict) and str(row.get("target_id", "")) == payload.target_id), None)
    if match is None:
        raise HTTPException(status_code=404, detail="Target was not present in this project's saved association results.")
    reviews = dict((project.investigation_state or {}).get("target_reviews", {}))
    reviews[payload.target_id] = {
        "run_id": run.id,
        "classification": payload.classification,
        "intervention_direction": payload.intervention_direction,
        "rationale": payload.rationale,
        "approved_for_structure_review": payload.approved_for_structure_review,
        "reviewed_by": user.id,
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "association_score": match.get("score"),
        "limitations": "Researcher review is a hypothesis decision, not efficacy evidence. Confirm mechanism and direction from primary evidence before screening.",
    }
    project.investigation_state = {**(project.investigation_state or {}), "target_reviews": reviews}
    _save_investigation_state(project, stage="target_review", status="awaiting_structure_review" if payload.approved_for_structure_review else "reviewed", detail="Target classification is researcher-entered and still requires structure suitability review.")
    db.commit()
    return {"project_id": project.id, "target_id": payload.target_id, **reviews[payload.target_id]}


@router.post("/projects/{project_id}/compound-discovery", response_model=RDPLMIDiscoveryRunOut)
def discover_project_compound(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RDPLMIDiscoveryRunOut:
    """Resolve a compound-name input through the existing PubChem adapter."""
    project = _owned_project(db, project_id, user)
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived research projects cannot start new searches.")
    if not project.external_data_consent:
        raise HTTPException(status_code=403, detail="Enable this project's external-data consent before searching PubChem.")
    if project.input_type != "compound_name":
        raise HTTPException(status_code=409, detail="PubChem name resolution requires a compound-name project input.")

    try:
        result = search_pubchem_compound(project.input_value)
        results = [{
            "name": project.input_value,
            "pubchem_cid": result["cid"],
            "iupac_name": result.get("iupac_name"),
            "molecular_formula": result.get("molecular_formula"),
            "molecular_weight": result.get("molecular_weight"),
            "canonical_smiles": result.get("canonical_smiles"),
            "isomeric_smiles": result.get("isomeric_smiles"),
            "connectivity_smiles": result.get("connectivity_smiles"),
            "smiles_source_field": result.get("smiles_source_field"),
            "smiles_representation": result.get("smiles_representation"),
            "stereochemistry_available": result.get("stereochemistry_available", False),
            "source_url": result["source_url"],
            "requires_researcher_review": True,
            "limitations": "PubChem name resolution is an identity candidate; verify synonyms, stereochemistry, salts and the intended material before use.",
        }]
        run_status = "completed"
        provenance = {
            "provider": "PubChem PUG REST",
            "retrieval_method": "existing authenticated MoliDock compound-name resolver",
            "query": project.input_value,
            "full_text_ingested": False,
            "limitations": "Confirm chemical identity and stereochemistry before computational handoff.",
        }
    except HTTPException as exc:
        results = []
        category = _pubchem_failure_category(exc)
        run_status = "empty" if category == "compound_not_found" else "failed"
        failure_messages = {
            "compound_not_found": "Compound not found in PubChem.",
            "provider_timeout": "PubChem did not respond before the request timeout.",
            "connection_failure": "Could not connect to PubChem.",
            "rate_limited": "PubChem rate-limited this request. Retry later.",
            "unsupported_chemical_identity_data": "PubChem did not return a supported chemical structure representation.",
            "invalid_provider_response": "PubChem returned a response that failed validation.",
        }
        provenance = {
            "provider": "PubChem PUG REST",
            "query": project.input_value,
            "failure_category": category,
            "failure": failure_messages[category],
            "provider_status": exc.status_code,
            "full_text_ingested": False,
        }

    run = RDPLMIDiscoveryRun(
        project_id=project.id,
        provider="PubChem",
        capability="compound_identity_resolution",
        query=project.input_value,
        status=run_status,
        result_count=len(results),
        results=results,
        provenance=provenance,
        retrieved_at=datetime.now(timezone.utc),
    )
    db.add(run)
    _save_investigation_state(project, stage="compound_identity_review", status="awaiting_researcher_review" if run_status == "completed" else run_status, detail="Confirm the exact chemical identity and stereochemistry before molecular preparation.")
    db.commit()
    db.refresh(run)
    return RDPLMIDiscoveryRunOut.model_validate(run)


@router.put("/projects/{project_id}/compound-identity")
def select_project_compound_identity(
    project_id: str,
    payload: RDPLMISelectCompound,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Confirm a saved PubChem identity candidate without launching modeling."""
    project = _owned_project(db, project_id, user)
    if project.input_type != "compound_name":
        raise HTTPException(status_code=409, detail="PubChem identity confirmation is only supported for compound-name projects.")
    runs = db.execute(select(RDPLMIDiscoveryRun).where(
        RDPLMIDiscoveryRun.project_id == project.id,
        RDPLMIDiscoveryRun.capability == "compound_identity_resolution",
        RDPLMIDiscoveryRun.provider == "PubChem",
        RDPLMIDiscoveryRun.status == "completed",
    ).order_by(desc(RDPLMIDiscoveryRun.retrieved_at)).limit(20)).scalars().all()
    candidate = next((item for run in runs for item in run.results if isinstance(item, dict) and item.get("pubchem_cid") == payload.pubchem_cid), None)
    if candidate is None:
        raise HTTPException(status_code=404, detail="Compound candidate was not found in this project's saved PubChem results.")
    state = dict(project.investigation_state or {})
    state["resolved_compound_profile"] = {
        "pubchem_cid": candidate["pubchem_cid"],
        "name": candidate.get("name", project.input_value),
        "iupac_name": candidate.get("iupac_name"),
        "molecular_formula": candidate.get("molecular_formula"),
        "molecular_weight": candidate.get("molecular_weight"),
        "isomeric_smiles": candidate.get("isomeric_smiles"),
        "smiles_representation": candidate.get("smiles_representation"),
        "source_url": candidate.get("source_url"),
        "confirmed_at": datetime.now(timezone.utc).isoformat(),
        "confirmation": "Researcher-confirmed identity candidate; this does not validate sample purity, biological activity, or efficacy.",
    }
    project.investigation_state = state
    _save_investigation_state(project, stage="confirmed_compound_identity", status="completed", detail="Researcher confirmed the PubChem identity candidate; preparation and ADMET remain separate reviewable steps.")
    db.commit()
    return {"project_id": project.id, **project.investigation_state["resolved_compound_profile"]}


@router.put("/projects/{project_id}/smiles-identity")
def select_project_smiles_identity(
    project_id: str,
    payload: RDPLMISelectSmilesIdentity,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Confirm a project-owned local SMILES normalization result."""
    project = _owned_project(db, project_id, user)
    if project.input_type != "smiles":
        raise HTTPException(status_code=409, detail="Local SMILES identity confirmation requires a SMILES project input.")
    runs = db.execute(
        select(RDPLMIDiscoveryRun).where(
            RDPLMIDiscoveryRun.project_id == project.id,
            RDPLMIDiscoveryRun.capability == "smiles_identity_resolution",
            RDPLMIDiscoveryRun.status == "completed",
        ).order_by(desc(RDPLMIDiscoveryRun.retrieved_at)).limit(20)
    ).scalars().all()
    selected_identity = next((
        (run, item) for run in runs for item in run.results
        if isinstance(item, dict) and item.get("canonical_isomeric_smiles") == payload.canonical_isomeric_smiles
    ), None)
    if selected_identity is None:
        raise HTTPException(status_code=404, detail="Normalized structure was not found in this project's saved identity results.")
    identity_run, candidate = selected_identity
    state = dict(project.investigation_state or {})
    state["resolved_compound_profile"] = {
        "input_type": "smiles",
        "canonical_isomeric_smiles": candidate["canonical_isomeric_smiles"],
        "molecular_formula": candidate.get("molecular_formula"),
        "molecular_weight": candidate.get("molecular_weight"),
        "inchikey": candidate.get("inchikey"),
        "stereochemistry_present": candidate.get("stereochemistry_present", False),
        "provider": identity_run.provider,
        "confirmed_at": datetime.now(timezone.utc).isoformat(),
        "confirmed_by": user.id,
        "confirmation": "Researcher-confirmed local identity normalization; not an external database match or sample verification.",
    }
    project.investigation_state = state
    _save_investigation_state(
        project,
        stage="confirmed_compound_identity",
        status="completed",
        detail="Researcher confirmed the locally normalized SMILES; preparation and property analysis remain separate reviewable steps.",
    )
    db.commit()
    return {"project_id": project.id, **project.investigation_state["resolved_compound_profile"]}


@router.get("/projects/{project_id}/discoveries", response_model=list[RDPLMIDiscoveryRunOut])
def list_project_discoveries(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[RDPLMIDiscoveryRunOut]:
    project = _owned_project(db, project_id, user)
    runs = db.execute(
        select(RDPLMIDiscoveryRun).where(RDPLMIDiscoveryRun.project_id == project.id)
        .order_by(desc(RDPLMIDiscoveryRun.retrieved_at), desc(RDPLMIDiscoveryRun.id)).limit(100)
    ).scalars().all()
    return [RDPLMIDiscoveryRunOut.model_validate(run) for run in runs]


@router.post("/projects/{project_id}/evidence/{record_id}", status_code=status.HTTP_201_CREATED)
def attach_project_evidence(
    project_id: str,
    record_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    project = _owned_project(db, project_id, user)
    record = db.get(RDPLMIRecord, record_id)
    if record is None or record.user_id != user.id:
        raise HTTPException(status_code=404, detail="RDPLMI evidence record not found")
    existing = db.execute(
        select(RDPLMIProjectEvidence).where(
            RDPLMIProjectEvidence.project_id == project.id,
            RDPLMIProjectEvidence.record_id == record.id,
        )
    ).scalar_one_or_none()
    if existing:
        return {"attached": True, "created": False, "record_id": record.id}
    db.add(RDPLMIProjectEvidence(project_id=project.id, record_id=record.id))
    project.updated_at = datetime.now(timezone.utc)
    db.commit()
    return {"attached": True, "created": True, "record_id": record.id}


@router.get("/projects/{project_id}/evidence", response_model=list[RDPLMIRecordOut])
def list_project_evidence(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[RDPLMIRecordOut]:
    project = _owned_project(db, project_id, user)
    records = db.execute(
        select(RDPLMIRecord).join(RDPLMIProjectEvidence, RDPLMIProjectEvidence.record_id == RDPLMIRecord.id)
        .where(RDPLMIProjectEvidence.project_id == project.id, RDPLMIRecord.user_id == user.id)
        .order_by(desc(RDPLMIProjectEvidence.created_at)).limit(200)
    ).scalars().all()
    return [RDPLMIRecordOut.model_validate(record) for record in records]


@router.post("/records/validate")
def validate_rdplmi_record(record: RDPLMIResearchRecord) -> dict:
    """Validate intake fields without storing or endorsing claims."""
    return {
        "valid": True,
        "persisted": False,
        "docking_started": False,
        "record": record.model_dump(mode="json"),
        "review_required": REVIEW_REQUIRED,
    }


@router.post(
    "/records",
    response_model=RDPLMIRecordOut,
    status_code=status.HTTP_201_CREATED,
)
def create_rdplmi_record(
    record: RDPLMIResearchRecord,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RDPLMIRecordOut:
    """Persist a validated intake record for the authenticated user only."""
    row = RDPLMIRecord(
        user_id=user.id,
        **record.model_dump(mode="json"),
    )
    try:
        db.add(row)
        db.commit()
        db.refresh(row)
    except Exception:
        db.rollback()
        raise
    return RDPLMIRecordOut.model_validate(row)


@router.get("/records", response_model=list[RDPLMIRecordOut])
def list_rdplmi_records(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[RDPLMIRecordOut]:
    rows = db.execute(
        select(RDPLMIRecord)
        .where(RDPLMIRecord.user_id == user.id)
        .order_by(desc(RDPLMIRecord.created_at), desc(RDPLMIRecord.id))
        .limit(100)
    ).scalars().all()
    return [RDPLMIRecordOut.model_validate(row) for row in rows]


@router.get("/records/{record_id}", response_model=RDPLMIRecordOut)
def get_rdplmi_record(
    record_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RDPLMIRecordOut:
    row = db.get(RDPLMIRecord, record_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="RDPLMI record not found",
        )
    return RDPLMIRecordOut.model_validate(row)
