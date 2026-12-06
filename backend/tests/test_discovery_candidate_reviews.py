from pathlib import Path
import shutil

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import (
    CompoundRecord,
    DiscoveryCandidateReview,
    Plan,
    RDPLMIProject,
    ScreeningCampaign,
    ScreeningCampaignItem,
    User,
)
from app.routers import discovery_candidates as discovery_candidate_router
from app.routers.discovery_candidates import create_candidate_review, decide_candidate, list_candidate_reviews
from app.schemas_discovery import CandidateReviewCreate, CandidateReviewDecision
from app.services.openbabel_identity import OpenBabelIdentityError


@pytest.fixture
def discovery_db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as db:
            yield db
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def _researcher(db: Session, email: str) -> User:
    user = User(email=email, password_hash="test", plan=Plan.lab)
    db.add(user)
    db.flush()
    return user


def _payload(stage: str, compound_id: str, **changes) -> CandidateReviewCreate:
    values = {
        "stage": stage,
        "compound_id": compound_id,
        "evidence_class": "researcher_assessment",
        "evidence_reference": "researcher-record:review-001",
        "evidence_summary": "Researcher review of supplied evidence and known limitations.",
        "criteria": {"potency evidence": "missing", "selectivity evidence": "not assessed"},
        "rationale": "Retain this candidate for reviewed follow-up based on available evidence.",
    }
    values.update(changes)
    return CandidateReviewCreate(**values)


def test_candidate_lineage_requires_accepted_parent_and_persists_decisions(discovery_db: Session):
    db = discovery_db
    user = _researcher(db, "lineage@example.org")
    compound = CompoundRecord(user_id=user.id, name="Compound A", input_smiles="CCO", canonical_smiles="CCO", source="manual", descriptor_json={})
    db.add(compound)
    db.commit()

    hit = create_candidate_review(_payload("hit", compound.id), db, user)
    assert hit.decision == "pending"
    assert hit.provenance_json["result_class"] == "researcher_assessment_not_independently_verified"

    with pytest.raises(HTTPException) as blocked:
        create_candidate_review(_payload("lead", compound.id, parent_candidate_id=hit.id), db, user)
    assert blocked.value.status_code == 409

    decide_candidate(hit.id, CandidateReviewDecision(decision="accepted", rationale="Accept for a lead-stage evidence review."), db, user)
    lead = create_candidate_review(_payload("lead", compound.id, parent_candidate_id=hit.id), db, user)
    assert lead.parent_candidate_id == hit.id
    assert lead.provenance_json["parent_candidate_id"] == hit.id
    assert lead.provenance_json["submitted_claim_status"] == "not_applicable"

    decide_candidate(lead.id, CandidateReviewDecision(decision="accepted", rationale="Accept for one documented optimization assessment."), db, user)
    with pytest.raises(HTTPException) as unchanged:
        create_candidate_review(_payload("optimization", compound.id, parent_candidate_id=lead.id), db, user)
    assert unchanged.value.status_code == 422
    analog = CompoundRecord(user_id=user.id, name="Registered analog", input_smiles="CCOC", canonical_smiles="CCOC", source="manual", descriptor_json={})
    db.add(analog)
    db.commit()
    optimization = create_candidate_review(_payload("optimization", analog.id, parent_candidate_id=lead.id), db, user)
    assert optimization.parent_candidate_id == lead.id
    assert optimization.provenance_json["result_class"] == "review_record_not_new_calculation"
    assert optimization.provenance_json["structure_change_status"].startswith("distinct_structure_input")
    assert len(lead.provenance_json["decision_history"]) == 1


def test_computational_hit_requires_completed_owned_result_and_snapshots_score(discovery_db: Session):
    db = discovery_db
    user = _researcher(db, "campaign-owner@example.org")
    compound = CompoundRecord(user_id=user.id, name="Screened", input_smiles="CCO", canonical_smiles="CCO", source="manual", descriptor_json={})
    db.add(compound)
    db.flush()
    campaign = ScreeningCampaign(
        user_id=user.id, title="bounded campaign", status="completed", source_job_id="source",
        target_review_json={"target_id": "T-1"}, compound_ids_json=[compound.id], parameters_json={},
        resource_estimate_json={}, resource_approval_json={},
    )
    db.add(campaign)
    db.flush()
    item = ScreeningCampaignItem(campaign_id=campaign.id, compound_id=compound.id, status="completed", result_json={"best_affinity_kcal_mol": -7.25, "provenance": {"engine": "Vina"}})
    db.add(item)
    db.commit()

    record = create_candidate_review(_payload(
        "hit", compound.id,
        evidence_class="computational_screening",
        screening_campaign_id=campaign.id,
        screening_item_id=item.id,
    ), db, user)
    assert record.campaign_id == campaign.id
    assert record.provenance_json["docking_affinity_kcal_mol"] == -7.25
    assert record.provenance_json["result_class"] == "computational_prediction"
    assert "not experimental" in record.provenance_json["limitations"][0]


def test_computational_hit_rejects_missing_or_nonfinite_result(discovery_db: Session):
    db = discovery_db
    user = _researcher(db, "invalid-result@example.org")
    compound = CompoundRecord(user_id=user.id, name="Screened", input_smiles="CCO", canonical_smiles="CCO", source="manual", descriptor_json={})
    db.add(compound)
    db.flush()
    campaign = ScreeningCampaign(user_id=user.id, title="campaign", status="completed", source_job_id="source", target_review_json={}, compound_ids_json=[compound.id], parameters_json={}, resource_estimate_json={}, resource_approval_json={})
    db.add(campaign)
    db.flush()
    item = ScreeningCampaignItem(campaign_id=campaign.id, compound_id=compound.id, status="completed", result_json={"best_affinity_kcal_mol": float("nan")})
    db.add(item)
    db.commit()
    payload = _payload("hit", compound.id, evidence_class="computational_screening", screening_campaign_id=campaign.id, screening_item_id=item.id)
    with pytest.raises(HTTPException) as invalid:
        create_candidate_review(payload, db, user)
    assert invalid.value.status_code == 422

    with pytest.raises(HTTPException) as missing:
        create_candidate_review(_payload("hit", compound.id, evidence_class="computational_screening"), db, user)
    assert missing.value.status_code == 422


def test_candidate_review_is_owner_scoped_and_stage_list_is_bounded(discovery_db: Session):
    db = discovery_db
    owner = _researcher(db, "owner@example.org")
    other = _researcher(db, "other@example.org")
    compound = CompoundRecord(user_id=owner.id, name="Private", input_smiles="CCO", canonical_smiles="CCO", source="manual", descriptor_json={})
    db.add(compound)
    db.commit()
    record = create_candidate_review(_payload("hit", compound.id), db, owner)

    with pytest.raises(HTTPException) as denied:
        decide_candidate(record.id, CandidateReviewDecision(decision="accepted", rationale="Cross-user attempt must not expose private records."), db, other)
    assert denied.value.status_code == 404
    assert list_candidate_reviews("lead", db, other) == []
    assert db.get(DiscoveryCandidateReview, record.id).decision == "pending"


def test_lead_and_optimization_can_start_from_direct_prepared_structure(discovery_db: Session):
    db = discovery_db
    user = _researcher(db, "standalone-candidates@example.org")
    ligand_a = "ROOT\nATOM      1  C1  LIG A   1       0.000   0.000   0.000  0.00  0.00     0.000 C\nENDROOT\nTORSDOF 0"
    ligand_b = ligand_a.replace("0.000   0.000   0.000", "1.500   0.000   0.000")
    lead = create_candidate_review(_payload(
        "lead", None,
        structure_name="Externally sourced lead",
        structure_input=ligand_a,
        structure_format="pdbqt",
        evidence_summary="Imported assay and literature evidence, independently supplied by researcher.",
    ), db, user)
    assert lead.compound_id is None
    assert lead.parent_candidate_id is None
    assert lead.structure_name == "Externally sourced lead"
    assert lead.structure_validation_status == "pdbqt_syntax_coordinates_validated_chemical_identity_unverified"
    assert lead.provenance_json["result_class"] == "review_record_not_new_calculation"

    optimized_review = create_candidate_review(_payload(
        "optimization", None,
        structure_name="Proposed analog",
        structure_input=ligand_b,
        structure_format="pdbqt",
        evidence_summary="Researcher supplied an independently prepared analog for comparative review.",
    ), db, user)
    assert optimized_review.compound_id is None
    assert optimized_review.parent_candidate_id is None
    assert optimized_review.structure_validation_status == lead.structure_validation_status


@pytest.mark.skipif(shutil.which("obabel") is None, reason="Open Babel executable is unavailable")
def test_direct_smiles_uses_openbabel_identity_when_available(discovery_db: Session):
    db = discovery_db
    user = _researcher(db, "direct-smiles@example.org")
    record = create_candidate_review(_payload(
        "lead", None,
        structure_name="Researcher input",
        structure_input="CCO",
        structure_format="smiles",
        evidence_summary="Structure supplied directly; chemistry-dependent execution remains gated.",
    ), db, user)
    assert record.structure_input == "CCO"
    assert record.structure_validation_status == "openbabel_identity_parsed_activity_unverified"
    assert record.provenance_json["structure_sha256"]
    identity = record.provenance_json["chemical_identity"]
    assert identity["formula"] == "C2H6O"
    assert identity["molecular_weight_g_mol"] == pytest.approx(46.0684, abs=0.0001)
    assert identity["inchikey"] == "LFQSCWFLJHTTHZ-UHFFFAOYSA-N"
    assert "does not establish biological activity" in record.provenance_json["identity_note"]


def test_direct_smiles_identity_failure_does_not_block_candidate_record_when_engine_unavailable(discovery_db: Session, monkeypatch):
    db = discovery_db
    user = _researcher(db, "identity-engine-unavailable@example.org")
    monkeypatch.setattr(
        discovery_candidate_router,
        "analyze_smiles_identity",
        lambda _smiles: (_ for _ in ()).throw(OpenBabelIdentityError("missing", unavailable=True)),
    )
    record = create_candidate_review(_payload(
        "lead", None,
        structure_name="Researcher input",
        structure_input="CCO",
        structure_format="smiles",
        evidence_summary="Direct structure retained while identity engine is unavailable.",
    ), db, user)
    assert record.structure_validation_status == "structure_identity_unverified_engine_unavailable"
    assert record.provenance_json["chemical_identity"] is None


@pytest.mark.skipif(shutil.which("obabel") is None, reason="Open Babel executable is unavailable")
def test_direct_invalid_smiles_is_rejected_when_openbabel_is_available(discovery_db: Session):
    db = discovery_db
    user = _researcher(db, "invalid-structure@example.org")
    with pytest.raises(HTTPException) as error:
        create_candidate_review(_payload(
            "lead", None,
            structure_name="Invalid structure",
            structure_input="C1CC",
            structure_format="smiles",
            evidence_summary="Invalid input rejection check with no record persistence.",
        ), db, user)
    assert error.value.status_code == 422


def test_standalone_lead_can_attach_to_rdplmi_project_without_shortlist_or_parent(discovery_db: Session):
    db = discovery_db
    owner = _researcher(db, "rdplmi-independent-lead@example.org")
    project = RDPLMIProject(
        user_id=owner.id,
        title="Imported rare-disease evidence",
        input_type="rare_disease",
        input_value="Example disease",
        investigation_state={"candidate_shortlist": []},
    )
    db.add(project)
    db.commit()

    record = create_candidate_review(_payload(
        "lead", None,
        structure_name="Externally sourced candidate",
        structure_input="ROOT\nATOM      1  C1  LIG A   1       0.000   0.000   0.000  0.00  0.00     0.000 C\nENDROOT\nTORSDOF 0",
        structure_format="pdbqt",
        rdplmi_project_id=project.id,
        evidence_summary="Imported external research evidence attached to the project without internal stage progression.",
    ), db, owner)

    assert record.rdplmi_project_id == project.id
    assert record.rdplmi_candidate_id is None
    assert record.parent_candidate_id is None
    assert record.compound_id is None


def test_direct_candidate_rejects_another_users_rdplmi_project(discovery_db: Session):
    db = discovery_db
    owner = _researcher(db, "rdplmi-project-owner@example.org")
    other = _researcher(db, "rdplmi-project-other@example.org")
    project = RDPLMIProject(
        user_id=owner.id,
        title="Private project",
        input_type="rare_disease",
        input_value="Example disease",
        investigation_state={},
    )
    db.add(project)
    db.commit()

    with pytest.raises(HTTPException) as denied:
        create_candidate_review(_payload(
            "optimization", None,
            structure_name="External analog",
            structure_input="C1CC1",
            structure_format="smiles",
            rdplmi_project_id=project.id,
            evidence_summary="External analog submitted for owner-isolated research assessment.",
        ), db, other)
    assert denied.value.status_code == 404


def test_rdplmi_integrated_review_requires_researcher_prioritized_shortlist(discovery_db: Session):
    db = discovery_db
    owner = _researcher(db, "rdplmi-lineage@example.org")
    compound = CompoundRecord(user_id=owner.id, name="RDPLMI compound", input_smiles="CCO", canonical_smiles="CCO", source="manual", descriptor_json={})
    db.add(compound)
    db.flush()
    project = RDPLMIProject(user_id=owner.id, title="Rare disease project", input_type="rare_disease", input_value="Example disease", investigation_state={
        "candidate_shortlist": [{"candidate_id": f"library:{compound.id}", "source_kind": "owner_compound_library", "source_record_id": compound.id, "review_status": "awaiting_researcher_review"}],
    })
    db.add(project)
    db.commit()
    payload = _payload("hit", compound.id, rdplmi_project_id=project.id, rdplmi_candidate_id=f"library:{compound.id}")
    with pytest.raises(HTTPException) as blocked:
        create_candidate_review(payload, db, owner)
    assert blocked.value.status_code == 409

    project.investigation_state = {"candidate_shortlist": [{"candidate_id": f"library:{compound.id}", "source_kind": "owner_compound_library", "source_record_id": compound.id, "review_status": "prioritize_for_followup"}]}
    db.commit()
    linked = create_candidate_review(payload, db, owner)
    assert linked.rdplmi_project_id == project.id
    assert linked.rdplmi_candidate_id == f"library:{compound.id}"
