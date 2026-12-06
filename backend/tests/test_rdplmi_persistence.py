import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import CandidateAnalysisRun, CompoundRecord, DockingJob, RDPLMIDiscoveryRun, RDPLMIProject, RDPLMIProjectEvidence, RDPLMIRecord, ScientificExecutionJob, ScreeningCampaign, ScreeningCampaignItem, User
from app.routers.rdplmi import (
    archive_project,
    add_coconut_candidate,
    add_library_compound_candidate,
    assign_shortlist_candidate_target,
    discover_project_target_structures,
    select_project_structure_candidate,
    attach_project_evidence,
    create_rdplmi_record,
    create_project,
    discover_project_targets,
    get_rdplmi_record,
    get_project,
    initiate_project_investigation,
    link_project_assay_analysis,
    list_project_assay_analyses,
    list_project_discoveries,
    list_project_evidence,
    list_project_shortlist,
    list_projects,
    list_rdplmi_records,
    link_shortlist_candidate_evidence,
    review_project_target,
    remove_shortlist_candidate,
    review_shortlist_candidate,
    select_project_compound_identity,
    select_project_smiles_identity,
    search_project_literature,
    resolve_project_disease,
    select_project_disease,
    set_project_consent,
    get_project_workflow, set_project_workflow_mode, review_project_workflow_stage,
    attach_project_workflow_discovery_output,
    attach_project_workflow_result,
)
from app.schemas_rdplmi import RDPLMIConsentUpdate, RDPLMISelectCompound, RDPLMISelectDisease, RDPLMISelectSmilesIdentity, RDPLMILiteratureSearch, RDPLMIProjectCreate, RDPLMIResearchRecord, RDPLMITargetReview, RDPLMIShortlistCoconut, RDPLMIShortlistLibraryCompound, RDPLMIShortlistRemove, RDPLMIShortlistReview, RDPLMIShortlistTargetAssignment, RDPLMIShortlistEvidenceLink, RDPLMISelectStructureCandidate, RDPLMIWorkflowModeUpdate, RDPLMIStageReview, RDPLMIWorkflowDiscoveryOutput, RDPLMIWorkflowResultOutput


@pytest.fixture
def db_session(tmp_path):
    db_path = tmp_path / "rdplmi-test.sqlite"
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def make_user(db, email):
    user = User(email=email, full_name="Test User", password_hash="test-hash")
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def make_record():
    return RDPLMIResearchRecord(
        rare_disease_name="Example rare disease",
        evidence_type="review",
        source_title="Example research source",
        source_url="https://example.org/research",
        evidence_summary="A synthetic summary used only for a persistence test.",
        limitations="Synthetic test data; no clinical or efficacy claim.",
    )


def test_record_persists_and_can_be_retrieved_by_owner(db_session):
    user = make_user(db_session, "owner@example.org")

    created = create_rdplmi_record(make_record(), db_session, user)

    assert created.id
    assert created.user_id == user.id
    assert created.rare_disease_name == "Example rare disease"

    db_session.expire_all()
    retrieved = get_rdplmi_record(created.id, db_session, user)
    assert retrieved.id == created.id
    assert retrieved.rare_disease_name == "Example rare disease"
    assert str(retrieved.source_url) == "https://example.org/research"


def test_record_is_not_visible_to_another_user(db_session):
    owner = make_user(db_session, "owner@example.org")
    other = make_user(db_session, "other@example.org")
    created = create_rdplmi_record(make_record(), db_session, owner)

    with pytest.raises(HTTPException) as exc:
        get_rdplmi_record(created.id, db_session, other)

    assert exc.value.status_code == 404


def test_list_returns_only_the_current_users_records(db_session):
    owner = make_user(db_session, "owner@example.org")
    other = make_user(db_session, "other@example.org")
    create_rdplmi_record(make_record(), db_session, owner)
    create_rdplmi_record(make_record(), db_session, other)

    records = list_rdplmi_records(db_session, owner)

    assert len(records) == 1
    assert records[0].user_id == owner.id


def test_database_stores_record_with_owner_foreign_key(db_session):
    owner = make_user(db_session, "owner@example.org")
    created = create_rdplmi_record(make_record(), db_session, owner)

    stored = db_session.execute(
        select(RDPLMIRecord).where(RDPLMIRecord.id == created.id)
    ).scalar_one()

    assert stored.user_id == owner.id
    assert stored.evidence_type == "review"
    assert stored.limitations.startswith("Synthetic test data")


def make_project():
    return RDPLMIProjectCreate(
        title="DMD research review",
        objective="Organize disease literature without asserting a treatment claim.",
        input_type="rare_disease",
        input_value="Duchenne muscular dystrophy",
    )


def test_project_is_private_persistent_and_archivable(db_session):
    owner = make_user(db_session, "project-owner@example.org")
    other = make_user(db_session, "project-other@example.org")
    created = create_project(make_project(), db_session, owner)

    assert created.external_data_consent is False
    assert created.status == "active"
    assert list_projects(False, db_session, owner)[0].id == created.id
    with pytest.raises(HTTPException) as exc:
        get_project(created.id, db_session, other)
    assert exc.value.status_code == 404


def test_workflow_is_owner_scoped_and_exposes_optional_research_branches(db_session):
    owner = make_user(db_session, "workflow-owner@example.org")
    other = make_user(db_session, "workflow-other@example.org")
    created = create_project(RDPLMIProjectCreate(title="Target-first study", objective="Review a supplied target and its available structure evidence.", input_type="uniprot_accession", input_value="P69905"), db_session, owner)
    plan = get_project_workflow(created.id, db_session, owner)
    stages = {stage["id"]: stage for stage in plan["stages"]}
    assert stages["disease_context"]["status"] == "skipped_with_justification"
    assert stages["target_discovery"]["status"] == "skipped_with_justification"
    assert stages["docking"]["status"] == "dependency_blocked"
    with pytest.raises(HTTPException) as exc:
        get_project_workflow(created.id, db_session, other)
    assert exc.value.status_code == 404


def test_workflow_automation_requires_explicit_bounded_approval_and_stage_review(db_session):
    owner = make_user(db_session, "workflow-mode@example.org")
    created = create_project(RDPLMIProjectCreate(title="Compound-first study", objective="Assess a researcher-provided compound identity before optional screening.", input_type="smiles", input_value="CCO"), db_session, owner)
    from app.models import RDPLMIProject
    project = db_session.get(RDPLMIProject, created.id)
    with pytest.raises(HTTPException) as exc:
        set_project_workflow_mode(created.id, RDPLMIWorkflowModeUpdate(mode="automated"), db_session, owner)
    assert exc.value.status_code == 422
    plan = set_project_workflow_mode(created.id, RDPLMIWorkflowModeUpdate(mode="automated", approved_operations=["chemical_identity"], max_jobs=1, max_runtime_minutes=15), db_session, owner)
    assert plan["mode"]["mode"] == "automated"
    assert "chemical_identity" in plan["mode"]["approved_operations"]
    plan = review_project_workflow_stage(created.id, "compound_identity", RDPLMIStageReview(decision="approve", rationale="Researcher confirms the supplied structure should proceed to identity checking."), db_session, owner)
    stage = next(item for item in plan["stages"] if item["id"] == "compound_identity")
    assert stage["status"] == "ready_for_execution"
    assert "no scientific engine is submitted" in " ".join(plan["guardrails"]).lower()
    assert project.investigation_state["workflow"]["reviews"]["compound_identity"]["reviewer_id"] == owner.id


def test_workflow_result_requires_real_compatible_project_run_and_explicit_review(db_session):
    owner = make_user(db_session, "workflow-output@example.org")
    created = create_project(RDPLMIProjectCreate(title="Compound identity review", objective="Confirm the identity of a researcher-provided molecular structure.", input_type="smiles", input_value="CCO"), db_session, owner)
    run = RDPLMIDiscoveryRun(project_id=created.id, provider="Open Babel", capability="smiles_identity_resolution", query="CCO", status="completed", result_count=1, results=[{"canonical_smiles": "CCO"}], provenance={"operation": "identity resolution"})
    db_session.add(run)
    db_session.commit()
    with pytest.raises(HTTPException) as exc:
        attach_project_workflow_discovery_output(created.id, "compound_identity", RDPLMIWorkflowDiscoveryOutput(discovery_run_id=run.id), db_session, owner)
    assert exc.value.status_code == 409
    review_project_workflow_stage(created.id, "compound_identity", RDPLMIStageReview(decision="approve", rationale="Allow identity resolution for the supplied researcher structure."), db_session, owner)
    plan = attach_project_workflow_discovery_output(created.id, "compound_identity", RDPLMIWorkflowDiscoveryOutput(discovery_run_id=run.id), db_session, owner)
    stage = next(item for item in plan["stages"] if item["id"] == "compound_identity")
    assert stage["status"] == "awaiting_scientific_review"
    assert stage["output_reference"]["digest_sha256"]
    plan = review_project_workflow_stage(created.id, "compound_identity", RDPLMIStageReview(decision="approve", rationale="The resolved canonical identity matches the supplied structure."), db_session, owner)
    stage = next(item for item in plan["stages"] if item["id"] == "compound_identity")
    assert stage["status"] == "completed_with_verified_outputs"

    archived = archive_project(created.id, db_session, owner)
    assert archived.status == "archived"
    assert list_projects(False, db_session, owner) == []
    assert list_projects(True, db_session, owner)[0].status == "archived"


def test_workflow_attaches_completed_modelling_job_and_detects_stale_result(db_session):
    owner = make_user(db_session, "workflow-modelling-job@example.org")
    other = make_user(db_session, "workflow-modelling-other@example.org")
    project = create_project(RDPLMIProjectCreate(title="Modelling result", objective="Review a bounded molecular mechanics result.", input_type="smiles", input_value="CCO"), db_session, owner)
    review_project_workflow_stage(project.id, "optimization", RDPLMIStageReview(decision="skip", rationale="This project has no approved optimization request yet."), db_session, owner)
    job = ScientificExecutionJob(owner_id=owner.id, operation="mm_minimize", status="completed", input_json={"smiles": "CCO"}, result_json={"final_potential_energy": -1.25})
    db_session.add(job)
    db_session.commit()

    with pytest.raises(HTTPException) as exc:
        attach_project_workflow_result(project.id, "modelling", RDPLMIWorkflowResultOutput(result_type="scientific_execution_job", result_id=job.id), db_session, other)
    assert exc.value.status_code == 404

    plan = attach_project_workflow_result(project.id, "modelling", RDPLMIWorkflowResultOutput(result_type="scientific_execution_job", result_id=job.id), db_session, owner)
    stage = next(item for item in plan["stages"] if item["id"] == "modelling")
    assert stage["status"] == "awaiting_scientific_review"
    assert stage["output_reference"]["digest_sha256"]
    review_project_workflow_stage(project.id, "modelling", RDPLMIStageReview(decision="approve", rationale="The reported energy and limits were reviewed for this project."), db_session, owner)
    db_session.expire_all()
    stored_job = db_session.get(ScientificExecutionJob, job.id)
    stored_job.result_json = {"final_potential_energy": -0.75}
    db_session.commit()
    plan = get_project_workflow(project.id, db_session, owner)
    stage = next(item for item in plan["stages"] if item["id"] == "modelling")
    assert stage["status"] == "stale_reference"
    with pytest.raises(HTTPException) as exc:
        review_project_workflow_stage(project.id, "modelling", RDPLMIStageReview(decision="approve", rationale="Reject approval because the source result changed."), db_session, owner)
    assert exc.value.status_code == 409
    plan = attach_project_workflow_result(project.id, "modelling", RDPLMIWorkflowResultOutput(result_type="scientific_execution_job", result_id=job.id), db_session, owner)
    stage = next(item for item in plan["stages"] if item["id"] == "modelling")
    assert stage["status"] == "awaiting_scientific_review"


def test_workflow_attaches_owned_completed_screening_campaign_and_detects_stale_items(db_session):
    owner = make_user(db_session, "workflow-screening@example.org")
    other = make_user(db_session, "workflow-screening-other@example.org")
    project = create_project(RDPLMIProjectCreate(title="Screening result", objective="Review completed screening evidence.", input_type="smiles", input_value="CCO"), db_session, owner)
    for stage_id in ("target_discovery", "target_review", "target_selection", "structure_discovery", "structure_validation", "receptor_preparation", "compound_identity", "ligand_preparation"):
        review_project_workflow_stage(project.id, stage_id, RDPLMIStageReview(decision="skip", rationale="This isolated handoff test uses an already completed independent campaign."), db_session, owner)
    docking = DockingJob(user_id=owner.id, protein_name="target", ligand_name="source", work_dir="test", status="completed", input_json={"seed": 7}, result_json={"score": -6.0})
    db_session.add(docking)
    db_session.flush()
    campaign = ScreeningCampaign(user_id=owner.id, title="bounded screen", status="completed", source_job_id=docking.id, target_review_json={"target": "example"}, compound_ids_json=["compound-1"], parameters_json={"exhaustiveness": 8}, resource_estimate_json={"cpu_seconds": 10}, resource_approval_json={})
    db_session.add(campaign)
    db_session.flush()
    item = ScreeningCampaignItem(campaign_id=campaign.id, status="completed", job_id=docking.id, result_json={"best_affinity_kcal_mol": -7.25, "engine": "recorded source"})
    db_session.add(item)
    db_session.commit()

    with pytest.raises(HTTPException) as exc:
        attach_project_workflow_result(project.id, "screening", RDPLMIWorkflowResultOutput(result_type="screening_campaign", result_id=campaign.id), db_session, other)
    assert exc.value.status_code == 404
    plan = attach_project_workflow_result(project.id, "screening", RDPLMIWorkflowResultOutput(result_type="screening_campaign", result_id=campaign.id), db_session, owner)
    stage = next(row for row in plan["stages"] if row["id"] == "screening")
    assert stage["status"] == "awaiting_scientific_review"
    assert stage["output_reference"]["digest_sha256"]
    review_project_workflow_stage(project.id, "screening", RDPLMIStageReview(decision="approve", rationale="Review campaign parameters and each completed compound result."), db_session, owner)
    item.result_json = {"best_affinity_kcal_mol": -8.1, "engine": "recorded source"}
    db_session.commit()
    stage = next(row for row in get_project_workflow(project.id, db_session, owner)["stages"] if row["id"] == "screening")
    assert stage["status"] == "stale_reference"


def test_project_literature_search_requires_explicit_consent_and_persists_provenance(db_session, monkeypatch):
    import app.routers.rdplmi as router

    owner = make_user(db_session, "consent-owner@example.org")
    project = create_project(make_project(), db_session, owner)
    query = RDPLMILiteratureSearch(query="Duchenne muscular dystrophy", limit=3)
    with pytest.raises(HTTPException) as exc:
        search_project_literature(project.id, query, db_session, owner)
    assert exc.value.status_code == 403

    consented = set_project_consent(project.id, RDPLMIConsentUpdate(consented=True), db_session, owner)
    assert consented.external_data_consent is True
    assert consented.external_data_consent_at is not None
    monkeypatch.setattr(router, "search_pubmed", lambda query, limit: [{
        "source_identifier": "12345", "title": "Fixture citation", "url": "https://pubmed.ncbi.nlm.nih.gov/12345/",
        "year": 2024, "snippet": "Fixture abstract", "metadata": {"source": "PubMed", "full_text_ingested": False},
    }])
    run = search_project_literature(project.id, query, db_session, owner)
    assert run.provider == "PubMed"
    assert run.status == "completed"
    assert run.result_count == 1
    assert run.results[0]["source_identifier"] == "12345"
    assert "not entity resolution" in run.provenance["interpretation"]
    assert list_project_discoveries(project.id, db_session, owner)[0].id == run.id
    stored = db_session.get(RDPLMIDiscoveryRun, run.id)
    assert stored.project_id == project.id


def test_project_persists_provider_failure_without_fabricating_results(db_session, monkeypatch):
    import app.routers.rdplmi as router

    owner = make_user(db_session, "failed-provider@example.org")
    project = create_project(make_project(), db_session, owner)
    set_project_consent(project.id, RDPLMIConsentUpdate(consented=True), db_session, owner)

    def unavailable(_query, *, limit):
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(router, "search_pubmed", unavailable)
    run = search_project_literature(project.id, RDPLMILiteratureSearch(query="DMD literature"), db_session, owner)
    assert run.status == "failed"
    assert run.result_count == 0
    assert run.results == []


def test_project_evidence_attachment_enforces_record_owner_and_is_idempotent(db_session):
    owner = make_user(db_session, "evidence-owner@example.org")
    other = make_user(db_session, "evidence-other@example.org")
    project = create_project(make_project(), db_session, owner)
    owned_record = create_rdplmi_record(make_record(), db_session, owner)
    private_record = create_rdplmi_record(make_record(), db_session, other)

    first = attach_project_evidence(project.id, owned_record.id, db_session, owner)
    second = attach_project_evidence(project.id, owned_record.id, db_session, owner)
    assert first == {"attached": True, "created": True, "record_id": owned_record.id}
    assert second == {"attached": True, "created": False, "record_id": owned_record.id}
    assert len(list_project_evidence(project.id, db_session, owner)) == 1
    assert db_session.query(RDPLMIProjectEvidence).count() == 1
    with pytest.raises(HTTPException) as exc:
        attach_project_evidence(project.id, private_record.id, db_session, owner)
    assert exc.value.status_code == 404


def test_coconut_shortlist_reloads_exact_read_only_source_and_is_idempotent(db_session, monkeypatch, tmp_path):
    from types import SimpleNamespace
    import app.routers.rdplmi as router

    owner = make_user(db_session, "coconut-shortlist-owner@example.org")
    project = create_project(make_project(), db_session, owner)
    source_path = tmp_path / "read-only-source.sqlite"
    monkeypatch.setattr(router, "get_settings", lambda: SimpleNamespace(coconut_catalog_path=source_path, server_coconut_catalog_path=source_path))
    monkeypatch.setattr(router, "get_coconut_catalog_record", lambda path, record_id: {
        "id": "cat-1", "name": "Catalog molecule", "canonical_smiles": "CCO", "inchikey": "ABCDEFGHIJKLMN-ABCDEFGHIJ-A",
        "molecular_formula": "C2H6O", "molecular_weight": 46.07, "provider": "COCONUT",
        "provider_record_id": "COC-1", "provider_version": "2026-11", "license_id": "CC0-1.0",
        "commercial_use": True, "redistribution_allowed": True, "attribution": "COCONUT",
        "provenance": {"source_archive_sha256": "a" * 64}, "occurrence_count": 0,
    } if record_id == "cat-1" else None)

    first = add_coconut_candidate(project.id, RDPLMIShortlistCoconut(catalog_record_id="cat-1"), db_session, owner)
    second = add_coconut_candidate(project.id, RDPLMIShortlistCoconut(catalog_record_id="cat-1"), db_session, owner)
    assert first["created"] is True
    assert second["created"] is False
    candidate = first["candidate"]
    assert candidate["provider_version"] == "2026-11"
    assert candidate["structure_identity_status"] == "catalog_record_identity_not_revalidated"
    assert candidate["catalog_occurrence_count"] == 0
    assert "disease relevance" in candidate["provenance"]["limitations"]
    db_session.expire_all()
    restored = list_project_shortlist(project.id, db_session, owner)
    assert len(restored["items"]) == 1
    assert restored["items"][0]["candidate_id"] == "coconut:cat-1"


def test_shortlist_enforces_project_ownership_and_coconut_configuration(db_session, monkeypatch):
    from types import SimpleNamespace
    import app.routers.rdplmi as router

    owner = make_user(db_session, "shortlist-private-owner@example.org")
    other = make_user(db_session, "shortlist-private-other@example.org")
    project = create_project(make_project(), db_session, owner)
    with pytest.raises(HTTPException) as exc:
        list_project_shortlist(project.id, db_session, other)
    assert exc.value.status_code == 404

    monkeypatch.setattr(router, "get_settings", lambda: SimpleNamespace(coconut_catalog_path=None))
    with pytest.raises(HTTPException) as exc:
        add_coconut_candidate(project.id, RDPLMIShortlistCoconut(catalog_record_id="cat-1"), db_session, owner)
    assert exc.value.status_code == 503
    assert list_project_shortlist(project.id, db_session, owner)["items"] == []


def test_shortlist_library_candidates_are_owner_scoped_and_removable(db_session):
    owner = make_user(db_session, "shortlist-library-owner@example.org")
    other = make_user(db_session, "shortlist-library-other@example.org")
    project = create_project(make_project(), db_session, owner)
    compound = CompoundRecord(user_id=owner.id, name="Owned molecule", input_smiles="CCO", canonical_smiles="CCO",
                             source="manual", source_identifier="", descriptor_json={})
    private_compound = CompoundRecord(user_id=other.id, name="Private molecule", input_smiles="CCC", canonical_smiles="CCC",
                                     source="manual", source_identifier="", descriptor_json={})
    db_session.add_all([compound, private_compound])
    db_session.commit()
    with pytest.raises(HTTPException) as exc:
        add_library_compound_candidate(project.id, RDPLMIShortlistLibraryCompound(compound_record_id=private_compound.id), db_session, owner)
    assert exc.value.status_code == 404

    added = add_library_compound_candidate(project.id, RDPLMIShortlistLibraryCompound(compound_record_id=compound.id), db_session, owner)
    assert added["candidate"]["name"] == "Owned molecule"
    assert added["candidate"]["review_status"] == "awaiting_researcher_review"
    removed = remove_shortlist_candidate(project.id, RDPLMIShortlistRemove(candidate_id=added["candidate"]["candidate_id"]), db_session, owner)
    assert removed["removed"] is True
    assert list_project_shortlist(project.id, db_session, owner)["items"] == []


def test_archived_project_shortlist_is_immutable(db_session):
    owner = make_user(db_session, "shortlist-archive-owner@example.org")
    project = create_project(make_project(), db_session, owner)
    archive_project(project.id, db_session, owner)
    with pytest.raises(HTTPException) as exc:
        remove_shortlist_candidate(project.id, RDPLMIShortlistRemove(candidate_id="coconut:cat-1"), db_session, owner)
    assert exc.value.status_code == 409


def test_shortlist_reader_rejects_corrupted_json_shape(db_session):
    owner = make_user(db_session, "shortlist-corruption-owner@example.org")
    project = create_project(make_project(), db_session, owner)
    project_row = db_session.get(RDPLMIProject, project.id)
    project_row.investigation_state = {"candidate_shortlist": ["unexpected scalar"]}
    db_session.commit()
    with pytest.raises(HTTPException) as exc:
        list_project_shortlist(project.id, db_session, owner)
    assert exc.value.status_code == 409


def test_candidate_review_persists_human_decision_without_claiming_validation(db_session, monkeypatch):
    from types import SimpleNamespace
    import app.routers.rdplmi as router

    owner = make_user(db_session, "shortlist-review-owner@example.org")
    project = create_project(make_project(), db_session, owner)
    unused_path = __import__("pathlib").Path("unused.sqlite")
    monkeypatch.setattr(router, "get_settings", lambda: SimpleNamespace(coconut_catalog_path=unused_path, server_coconut_catalog_path=unused_path))
    monkeypatch.setattr(router, "get_coconut_catalog_record", lambda path, record_id: {
        "id": "review-me", "name": "Review molecule", "canonical_smiles": "CCO", "inchikey": "",
        "molecular_formula": "", "molecular_weight": None, "provider": "COCONUT", "provider_record_id": "R1",
        "provider_version": "2026-11", "license_id": "CC0-1.0", "commercial_use": True,
        "redistribution_allowed": True, "attribution": "COCONUT", "provenance": {}, "occurrence_count": 0,
    })
    added = add_coconut_candidate(project.id, RDPLMIShortlistCoconut(catalog_record_id="review-me"), db_session, owner)
    result = review_shortlist_candidate(
        project.id,
        RDPLMIShortlistReview(review_status="prioritize_for_followup", rationale="Retain for human-reviewed target comparison."),
        candidate_id=added["candidate"]["candidate_id"], db=db_session, user=owner,
    )
    assert result["candidate"]["review_status"] == "prioritize_for_followup"
    assert result["candidate"]["researcher_review"]["reviewed_by"] == owner.id
    assert "not evidence" in result["candidate"]["researcher_review"]["limitations"]
    db_session.expire_all()
    persisted = list_project_shortlist(project.id, db_session, owner)["items"][0]
    assert persisted["researcher_review"]["rationale"] == "Retain for human-reviewed target comparison."


def test_candidate_target_followup_requires_prior_researcher_target_approval(db_session):
    owner = make_user(db_session, "shortlist-target-owner@example.org")
    project = create_project(make_project(), db_session, owner)
    compound = CompoundRecord(user_id=owner.id, name="Follow-up molecule", input_smiles="CCO", canonical_smiles="CCO",
                             source="manual", source_identifier="", descriptor_json={})
    db_session.add(compound)
    db_session.commit()
    added = add_library_compound_candidate(project.id, RDPLMIShortlistLibraryCompound(compound_record_id=compound.id), db_session, owner)
    candidate_id = added["candidate"]["candidate_id"]

    with pytest.raises(HTTPException) as exc:
        assign_shortlist_candidate_target(
            project.id, RDPLMIShortlistTargetAssignment(candidate_id=candidate_id, target_id="ENSG000001"), db_session, owner,
        )
    assert exc.value.status_code == 409

    persisted_project = db_session.get(RDPLMIProject, project.id)
    persisted_project.resolved_disease_identifier = "MONDO:0010679"
    persisted_project.investigation_state = {**persisted_project.investigation_state, "target_reviews": {
        "ENSG000001": {"run_id": "run-1", "classification": "associated", "intervention_direction": "unknown",
                        "association_score": 0.71, "approved_for_structure_review": True},
    }}
    db_session.commit()
    assigned = assign_shortlist_candidate_target(
        project.id, RDPLMIShortlistTargetAssignment(candidate_id=candidate_id, target_id="ENSG000001"), db_session, owner,
    )
    followup = assigned["candidate"]["planned_target_followup"]
    assert followup["target_id"] == "ENSG000001"
    assert followup["target_review_run_id"] == "run-1"
    assert "not evidence" in followup["meaning"]
    db_session.expire_all()
    assert list_project_shortlist(project.id, db_session, owner)["items"][0]["planned_target_followup"]["target_id"] == "ENSG000001"

    cleared = assign_shortlist_candidate_target(
        project.id, RDPLMIShortlistTargetAssignment(candidate_id=candidate_id), db_session, owner,
    )
    assert cleared["candidate"]["planned_target_followup"] is None


def test_target_structure_mapping_requires_consent_and_approved_project_target(db_session, monkeypatch):
    import app.routers.rdplmi as router

    owner = make_user(db_session, "target-structure-owner@example.org")
    project = create_project(make_project(), db_session, owner)
    project_row = db_session.get(RDPLMIProject, project.id)
    project_row.resolved_disease_identifier = "MONDO:0010679"
    association = RDPLMIDiscoveryRun(
        project_id=project.id, provider="Open Targets", capability="disease_target_associations", query="MONDO:0010679",
        status="completed", result_count=1, results=[{"target_id": "ENSG00000198947", "gene_symbol": "DMD", "target_name": "dystrophin"}], provenance={},
    )
    db_session.add(association)
    db_session.commit()
    project_row.investigation_state = {"target_reviews": {"ENSG00000198947": {
        "run_id": association.id, "classification": "causal", "intervention_direction": "increase",
        "approved_for_structure_review": True,
    }}}
    db_session.commit()
    with pytest.raises(HTTPException) as exc:
        discover_project_target_structures(project.id, "ENSG00000198947", db_session, owner)
    assert exc.value.status_code == 403

    set_project_consent(project.id, RDPLMIConsentUpdate(consented=True), db_session, owner)
    monkeypatch.setattr(router, "target_protein_structure_search", lambda gene, name: {
        "gene_symbol": gene,
        "queries": {"uniprot": "gene_exact:DMD AND organism_id:9606", "rcsb_pdb": "dystrophin DMD Homo sapiens"},
        "providers": {
            "uniprot": {"state": "ok", "records": [{"source_identifier": "P00001", "title": "Dystrophin", "url": "https://www.uniprot.org/uniprotkb/P00001"}]},
            "rcsb_pdb": {"state": "ok", "records": [{"source_identifier": "1ABC", "title": "1ABC", "url": "https://www.rcsb.org/structure/1ABC"}]},
        },
        "limitations": "PDB candidate needs chain review.",
    })
    run = discover_project_target_structures(project.id, "ENSG00000198947", db_session, owner)
    assert run.status == "completed" and run.result_count == 2
    assert run.provenance["target_review_run_id"] == association.id
    assert run.results[1]["requires_researcher_chain_review"] is True
    selected = select_project_structure_candidate(
        project.id,
        RDPLMISelectStructureCandidate(run_id=run.id, target_id="ENSG00000198947", pdb_id="1abc"),
        db_session,
        owner,
    )
    assert selected["selected_structure"]["pdb_id"] == "1ABC"
    assert selected["selected_structure"]["status"] == "candidate_selected_chain_and_quality_review_required"


def test_target_structure_selection_rejects_unreturned_pdb_identifier(db_session):
    owner = make_user(db_session, "target-structure-invalid-owner@example.org")
    project = create_project(make_project(), db_session, owner)
    project_row = db_session.get(RDPLMIProject, project.id)
    project_row.resolved_disease_identifier = "MONDO:0010679"
    project_row.investigation_state = {"target_reviews": {"ENSG1": {"approved_for_structure_review": True}},
                                       "candidate_shortlist": []}
    run = RDPLMIDiscoveryRun(project_id=project.id, provider="RCSB PDB", capability="target_structure_candidates", query="DMD",
                             status="completed", result_count=1, results=[{"mapping_kind": "pdb_structure_candidate", "target_id": "ENSG1", "source_identifier": "1ABC"}], provenance={})
    db_session.add(run)
    db_session.commit()
    with pytest.raises(HTTPException) as exc:
        select_project_structure_candidate(
            project.id, RDPLMISelectStructureCandidate(run_id=run.id, target_id="ENSG1", pdb_id="2DEF"), db_session, owner,
        )
    assert exc.value.status_code == 404


def test_mondo_disease_resolution_requires_consent_then_persists_selected_candidate(db_session, monkeypatch):
    import app.routers.rdplmi as router

    owner = make_user(db_session, "mondo-owner@example.org")
    project = create_project(make_project(), db_session, owner)
    with pytest.raises(HTTPException) as exc:
        resolve_project_disease(project.id, db_session, owner)
    assert exc.value.status_code == 403

    set_project_consent(project.id, RDPLMIConsentUpdate(consented=True), db_session, owner)
    monkeypatch.setattr(router, "search_mondo_diseases", lambda query: {
        "provider": "EMBL-EBI Ontology Lookup Service", "ontology": "MONDO", "query": query,
        "results": [{"label": "Duchenne muscular dystrophy", "obo_id": "MONDO:0010679",
                     "synonyms": ["DMD"], "description": "Fixture", "source_url": "https://www.ebi.ac.uk/ols4/", "requires_researcher_confirmation": True}],
        "ambiguous": False, "retrieval_method": "deterministic fixture", "limitations": "Fixture only.",
    })

    run = resolve_project_disease(project.id, db_session, owner)
    assert run.status == "completed" and run.result_count == 1
    assert run.provenance["full_text_ingested"] is False
    selected = select_project_disease(project.id, RDPLMISelectDisease(identifier="MONDO:0010679"), db_session, owner)
    assert selected.resolved_disease_identifier == "MONDO:0010679"
    assert selected.resolved_disease_profile["preferred_name"] == "Duchenne muscular dystrophy"
    assert "not implied" in selected.resolved_disease_profile["confirmation"]


def test_mondo_candidates_cannot_be_selected_across_project_owners(db_session):
    owner = make_user(db_session, "mondo-private-owner@example.org")
    other = make_user(db_session, "mondo-private-other@example.org")
    project = create_project(make_project(), db_session, owner)
    db_session.add(RDPLMIDiscoveryRun(
        project_id=project.id, provider="OLS4/MONDO", capability="disease_resolution", query="DMD",
        status="completed", result_count=1, results=[{"label": "DMD", "obo_id": "MONDO:0010679", "source_url": "https://www.ebi.ac.uk/ols4/"}],
        provenance={},
    ))
    db_session.commit()
    with pytest.raises(HTTPException) as exc:
        select_project_disease(project.id, RDPLMISelectDisease(identifier="MONDO:0010679"), db_session, other)
    assert exc.value.status_code == 404


def test_initiate_disease_investigation_is_consent_gated_and_waits_for_confirmation(db_session, monkeypatch):
    import app.routers.rdplmi as router

    owner = make_user(db_session, "initiate-disease@example.org")
    project = create_project(make_project(), db_session, owner)
    with pytest.raises(HTTPException) as exc:
        initiate_project_investigation(project.id, db_session, owner)
    assert exc.value.status_code == 403

    set_project_consent(project.id, RDPLMIConsentUpdate(consented=True), db_session, owner)
    monkeypatch.setattr(router, "search_mondo_diseases", lambda query: {
        "provider": "EMBL-EBI Ontology Lookup Service", "ontology": "MONDO", "query": query,
        "results": [{"label": "Duchenne muscular dystrophy", "obo_id": "MONDO:0010679",
                     "synonyms": ["DMD"], "description": "Fixture", "source_url": "https://www.ebi.ac.uk/ols4/",
                     "requires_researcher_confirmation": True}],
        "ambiguous": False, "retrieval_method": "deterministic fixture", "limitations": "Fixture only.",
    })
    result = initiate_project_investigation(project.id, db_session, owner)
    assert result["status"] == "awaiting_identity_confirmation"
    assert result["stages"][0]["stage"] == "disease_identity_resolution"
    runs = list_project_discoveries(project.id, db_session, owner)
    assert len(runs) == 1 and runs[0].provider == "OLS4/MONDO"
    assert db_session.get(RDPLMIProject, project.id).resolved_disease_identifier == ""
    assert db_session.get(RDPLMIProject, project.id).investigation_state["status"] == "awaiting_identity_confirmation"


def test_initiate_investigation_is_owner_scoped(db_session):
    owner = make_user(db_session, "initiate-owner@example.org")
    other = make_user(db_session, "initiate-other@example.org")
    project = create_project(make_project(), db_session, owner)
    with pytest.raises(HTTPException) as exc:
        initiate_project_investigation(project.id, db_session, other)
    assert exc.value.status_code == 404


def test_confirmed_disease_investigation_advances_once_to_targets_and_literature(db_session, monkeypatch):
    import app.routers.rdplmi as router

    owner = make_user(db_session, "disease-advance@example.org")
    project = create_project(RDPLMIProjectCreate(
        title="Confirmed disease research", objective="Review target evidence", input_type="rare_disease",
        input_value="Duchenne muscular dystrophy",
    ), db_session, owner)
    set_project_consent(project.id, RDPLMIConsentUpdate(consented=True), db_session, owner)
    project_record = db_session.get(RDPLMIProject, project.id)
    project_record.resolved_disease_identifier = "MONDO:0010679"
    project_record.resolved_disease_profile = {"preferred_name": "Duchenne muscular dystrophy", "identifier": "MONDO:0010679"}
    db_session.commit()
    monkeypatch.setattr(router, "search_disease_targets", lambda _identifier: {
        "provider": "Open Targets Platform", "disease_id": "MONDO:0010679", "disease_name": "Duchenne muscular dystrophy",
        "results": [{"target_id": "ENSG00000198947", "gene_symbol": "DMD", "target_name": "Dystrophin",
                     "association_score": 0.99, "requires_researcher_review": True}],
        "limitations": "Aggregate association evidence only.",
    })
    monkeypatch.setattr(router, "search_pubmed", lambda query, limit: [{
        "source_identifier": "fixture-dmd-1", "title": "DMD mechanism evidence", "url": "https://pubmed.ncbi.nlm.nih.gov/1/",
        "year": 2024, "snippet": "Fixture summary.", "metadata": {"source": "PubMed", "full_text_ingested": False},
    }])

    result = initiate_project_investigation(project.id, db_session, owner)
    assert result["status"] == "awaiting_researcher_review"
    assert [stage["stage"] for stage in result["stages"]] == ["disease_target_associations", "disease_literature_search"]
    saved = list_project_discoveries(project.id, db_session, owner)
    assert {run.capability for run in saved} >= {"disease_target_associations", "literature_search"}
    persisted = db_session.get(RDPLMIProject, project.id)
    assert persisted.investigation_state["status"] == "awaiting_researcher_review"
    assert persisted.resolved_disease_identifier == "MONDO:0010679"

    repeated = initiate_project_investigation(project.id, db_session, owner)
    assert repeated["status"] == "awaiting_researcher_review"
    assert len(list_project_discoveries(project.id, db_session, owner)) == 2


def test_initiate_smiles_performs_local_identity_review_without_external_consent(db_session):
    owner = make_user(db_session, "initiate-smiles@example.org")
    project = create_project(RDPLMIProjectCreate(
        title="SMILES local identity review", objective="", input_type="smiles", input_value="C[C@H](O)c1ccccc1",
    ), db_session, owner)
    result = initiate_project_investigation(project.id, db_session, owner)
    assert result["status"] == "awaiting_identity_confirmation"
    runs = list_project_discoveries(project.id, db_session, owner)
    assert len(runs) == 1 and runs[0].provider.startswith(("RDKit", "Open Babel"))
    assert runs[0].provenance["external_data_transmitted"] is False
    assert runs[0].provenance["identity_engine"] == runs[0].provider
    candidate = runs[0].results[0]
    assert candidate["stereochemistry_present"] is True
    assert candidate["molecular_formula"] == "C8H10O"
    if runs[0].provider.startswith("Open Babel"):
        assert candidate["inchikey"] and len(candidate["inchikey"]) == 27
    confirmed = select_project_smiles_identity(project.id, RDPLMISelectSmilesIdentity(
        canonical_isomeric_smiles=candidate["canonical_isomeric_smiles"],
    ), db_session, owner)
    persisted = db_session.get(RDPLMIProject, project.id)
    assert confirmed["canonical_isomeric_smiles"] == candidate["canonical_isomeric_smiles"]
    assert persisted.resolved_disease_identifier == ""
    assert persisted.investigation_state["current_stage"] == "confirmed_compound_identity"
    assert initiate_project_investigation(project.id, db_session, owner)["status"] == "completed"
    assert len(list_project_discoveries(project.id, db_session, owner)) == 1


def test_rdplmi_links_owner_assay_analysis_by_reference_and_detects_stale_source(db_session):
    owner = make_user(db_session, "assay-link-owner@example.org")
    other = make_user(db_session, "assay-link-other@example.org")
    project = create_project(RDPLMIProjectCreate(
        title="Independent assay evidence", objective="Review measured evidence", input_type="disease", input_value="Example disease",
    ), db_session, owner)
    analysis = CandidateAnalysisRun(
        user_id=owner.id, stage="hit", title="External assay measurements",
        input_json={"measurements": [{"measurement_id": "m1", "candidate_id": "A"}]},
        result_json={"analysis": "assay_grouping_and_pareto", "candidate_count": 1, "measurements_received": 1,
                     "groups": [{"group_id": "assay-group-1", "endpoint": "IC50", "assay_context": "enzyme", "candidates": [{"candidate_id": "A", "median": 7.0}]}]},
    )
    db_session.add(analysis)
    db_session.commit()

    linked = link_project_assay_analysis(project.id, analysis.id, db_session, owner)
    assert linked["created"] is True
    assert linked["reference"]["stage_completion"] is False
    duplicate = link_project_assay_analysis(project.id, analysis.id, db_session, owner)
    assert duplicate["created"] is False
    resolved = list_project_assay_analyses(project.id, db_session, owner)
    assert resolved["items"][0]["stale_source"] is False
    assert resolved["items"][0]["analysis"]["result"]["groups"][0]["endpoint"] == "IC50"

    with pytest.raises(HTTPException) as foreign:
        link_project_assay_analysis(project.id, analysis.id, db_session, other)
    assert foreign.value.status_code == 404
    analysis.result_json = {**analysis.result_json, "candidate_count": 2}
    db_session.commit()
    stale = list_project_assay_analyses(project.id, db_session, owner)
    assert stale["items"][0]["stale_source"] is True
    assert stale["items"][0]["analysis"] is None


def test_initiate_compound_project_persists_literature_without_disease_link(db_session, monkeypatch):
    import app.routers.rdplmi as router

    owner = make_user(db_session, "initiate-curcumin@example.org")
    project = create_project(RDPLMIProjectCreate(
        title="Curcumin literature lookup", objective="Compound-only literature retrieval",
        input_type="compound_name", input_value="Curcumin",
    ), db_session, owner)
    set_project_consent(project.id, RDPLMIConsentUpdate(consented=True), db_session, owner)
    monkeypatch.setattr(router, "search_pubmed", lambda query, limit: [{
        "source_identifier": "fixture-curcumin-1", "title": "Curcumin fixture record",
        "url": "https://pubmed.ncbi.nlm.nih.gov/1/", "year": None, "snippet": "Fixture only.",
        "metadata": {"source": "PubMed", "full_text_ingested": False},
    }])
    monkeypatch.setattr(router, "search_pubchem_compound", lambda name: {
        "cid": 969516, "iupac_name": "Curcumin", "molecular_formula": "C21H20O6", "molecular_weight": 368.4,
        "canonical_smiles": "COc1cc", "isomeric_smiles": "COc1cc", "connectivity_smiles": "COc1cc",
        "smiles_source_field": "IsomericSMILES", "smiles_representation": "stereochemical",
        "stereochemistry_available": True, "source_url": "https://pubchem.ncbi.nlm.nih.gov/compound/969516",
    })

    result = initiate_project_investigation(project.id, db_session, owner)
    assert result["status"] == "awaiting_identity_confirmation"
    assert [stage["stage"] for stage in result["stages"]] == ["compound_identity_resolution", "compound_literature_search"]
    run = list_project_discoveries(project.id, db_session, owner)[0]
    assert run.query == "Curcumin" and run.result_count == 1
    assert {item.capability for item in list_project_discoveries(project.id, db_session, owner)} >= {"literature_search", "compound_identity_resolution"}
    assert db_session.get(RDPLMIProject, project.id).resolved_disease_identifier == ""
    assert db_session.get(RDPLMIProject, project.id).investigation_state["current_stage"] == "compound_literature_search"


def test_target_review_is_saved_to_owner_project_and_keeps_limitations(db_session):
    owner = make_user(db_session, "target-review-owner@example.org")
    project = create_project(make_project(), db_session, owner)
    run = RDPLMIDiscoveryRun(
        project_id=project.id, provider="Open Targets", capability="disease_target_associations", query="MONDO:0010679",
        status="completed", result_count=1, results=[{"target_id": "ENSG00000198947", "gene_symbol": "DMD", "score": 0.99}], provenance={},
    )
    db_session.add(run); db_session.commit()
    result = review_project_target(project.id, RDPLMITargetReview(
        run_id=run.id, target_id="ENSG00000198947", classification="causal", intervention_direction="increase",
        rationale="Causal loss of function is supported by reviewed disease references.", approved_for_structure_review=False,
    ), db_session, owner)
    state = db_session.get(RDPLMIProject, project.id).investigation_state
    assert result["classification"] == "causal"
    assert state["target_reviews"]["ENSG00000198947"]["intervention_direction"] == "increase"
    assert "not efficacy evidence" in result["limitations"]


def test_compound_identity_confirmation_is_owner_scoped_and_does_not_start_modeling(db_session):
    owner = make_user(db_session, "compound-confirm-owner@example.org")
    other = make_user(db_session, "compound-confirm-other@example.org")
    project = create_project(RDPLMIProjectCreate(title="Curcumin identity", input_type="compound_name", input_value="Curcumin"), db_session, owner)
    run = RDPLMIDiscoveryRun(
        project_id=project.id, provider="PubChem", capability="compound_identity_resolution", query="Curcumin",
        status="completed", result_count=1, results=[{"pubchem_cid": 969516, "name": "Curcumin", "molecular_formula": "C21H20O6", "isomeric_smiles": "COc1cc", "source_url": "https://pubchem.ncbi.nlm.nih.gov/compound/969516"}], provenance={},
    )
    db_session.add(run); db_session.commit()
    with pytest.raises(HTTPException) as exc:
        select_project_compound_identity(project.id, RDPLMISelectCompound(pubchem_cid=969516), db_session, other)
    assert exc.value.status_code == 404
    selected = select_project_compound_identity(project.id, RDPLMISelectCompound(pubchem_cid=969516), db_session, owner)
    assert selected["pubchem_cid"] == 969516
    assert db_session.get(RDPLMIProject, project.id).investigation_state["status"] == "completed"
    assert db_session.query(RDPLMIDiscoveryRun).count() == 1


def test_disease_target_discovery_requires_confirmed_identity_and_persists_source_run(db_session, monkeypatch):
    import app.routers.rdplmi as router

    owner = make_user(db_session, "opentargets-owner@example.org")
    project = create_project(make_project(), db_session, owner)
    set_project_consent(project.id, RDPLMIConsentUpdate(consented=True), db_session, owner)
    with pytest.raises(HTTPException) as exc:
        discover_project_targets(project.id, db_session, owner)
    assert exc.value.status_code == 409

    project_row = db_session.get(RDPLMIProject, project.id)
    project_row.resolved_disease_identifier = "MONDO:0010679"
    project_row.resolved_disease_profile = {"preferred_name": "Duchenne muscular dystrophy"}
    db_session.commit()
    monkeypatch.setattr(router, "search_disease_targets", lambda mondo_id: {
        "provider": "Open Targets Platform", "disease_id": mondo_id,
        "disease_name": "Duchenne muscular dystrophy",
        "results": [{"target_id": "ENSG00000198947", "gene_symbol": "DMD", "target_name": "dystrophin",
                     "association_score": 0.86,
                     "association_score_interpretation": "Aggregate association evidence; not therapeutic probability.",
                     "organism": "Homo sapiens", "disease_id": mondo_id, "disease_name": "Duchenne muscular dystrophy",
                     "source_url": "https://platform.opentargets.org/disease/MONDO_0010679/associations",
                     "target_source_url": "https://platform.opentargets.org/target/ENSG00000198947",
                     "requires_researcher_review": True}],
        "limitations": "Aggregate association evidence is not target suitability.",
    })
    run = discover_project_targets(project.id, db_session, owner)
    assert run.provider == "Open Targets" and run.capability == "disease_target_associations"
    assert run.status == "completed" and run.result_count == 1
    assert run.results[0]["gene_symbol"] == "DMD"
    assert run.provenance["data_version"] == "not exposed in the response"


def test_disease_target_discovery_is_owner_scoped(db_session):
    owner = make_user(db_session, "opentargets-private-owner@example.org")
    other = make_user(db_session, "opentargets-private-other@example.org")
    project = create_project(make_project(), db_session, owner)
    with pytest.raises(HTTPException) as exc:
        discover_project_targets(project.id, db_session, other)
    assert exc.value.status_code == 404


def test_compound_discovery_requires_consent_and_persists_pubchem_identity(db_session, monkeypatch):
    import app.routers.rdplmi as router

    owner = make_user(db_session, "pubchem-project-owner@example.org")
    project = create_project(RDPLMIProjectCreate(
        title="Curcumin identity", objective="Compound identity only",
        input_type="compound_name", input_value="Curcumin",
    ), db_session, owner)
    with pytest.raises(HTTPException) as exc:
        router.discover_project_compound(project.id, db_session, owner)
    assert exc.value.status_code == 403

    set_project_consent(project.id, RDPLMIConsentUpdate(consented=True), db_session, owner)
    monkeypatch.setattr(router, "search_pubchem_compound", lambda name: {
        "query": name, "cid": 969516, "iupac_name": None, "molecular_formula": "C21H20O6",
        "molecular_weight": 368.4, "canonical_smiles": "COC1=C(C=CC(=C1)C=CC(=O)CC(=O)C=CC2=CC(=C(C=C2)O)OC)O", "source_url": "https://pubchem.ncbi.nlm.nih.gov/compound/969516",
        "isomeric_smiles": None, "connectivity_smiles": "COC1=C(C=CC(=C1)C=CC(=O)CC(=O)C=CC2=CC(=C(C=C2)O)OC)O",
        "smiles_source_field": "ConnectivitySMILES", "smiles_representation": "connectivity_only",
        "stereochemistry_available": False,
    })
    run = router.discover_project_compound(project.id, db_session, owner)
    assert run.status == "completed" and run.result_count == 1
    assert run.results[0]["pubchem_cid"] == 969516
    assert run.results[0]["requires_researcher_review"] is True
    assert run.results[0]["stereochemistry_available"] is False
    assert run.provenance["provider"] == "PubChem PUG REST"
    assert db_session.get(RDPLMIProject, project.id).resolved_disease_identifier == ""


def test_compound_discovery_is_owner_scoped(db_session):
    import app.routers.rdplmi as router

    owner = make_user(db_session, "pubchem-project-private@example.org")
    other = make_user(db_session, "pubchem-project-other@example.org")
    project = create_project(RDPLMIProjectCreate(
        title="Private compound", objective="", input_type="compound_name", input_value="Curcumin",
    ), db_session, owner)
    with pytest.raises(HTTPException) as exc:
        router.discover_project_compound(project.id, db_session, other)
    assert exc.value.status_code == 404


@pytest.mark.parametrize(
    ("status_code", "detail", "category", "run_status"),
    [
        (404, "Compound not found in PubChem", "compound_not_found", "empty"),
        (504, "PubChem request timed out", "provider_timeout", "failed"),
        (502, "PubChem connection failed", "connection_failure", "failed"),
        (429, "PubChem rate limit reached", "rate_limited", "failed"),
        (502, "PubChem returned an invalid property response", "invalid_provider_response", "failed"),
        (502, "PubChem returned unsupported chemical identity data", "unsupported_chemical_identity_data", "failed"),
    ],
)
def test_pubchem_failure_categories_are_persisted_without_rewriting_prior_runs(
    db_session, monkeypatch, status_code, detail, category, run_status,
):
    import app.routers.rdplmi as router

    owner = make_user(db_session, f"pubchem-failure-{category}@example.org")
    project = create_project(RDPLMIProjectCreate(
        title="PubChem failure history", objective="", input_type="compound_name", input_value="Curcumin",
    ), db_session, owner)
    set_project_consent(project.id, RDPLMIConsentUpdate(consented=True), db_session, owner)
    previous = RDPLMIDiscoveryRun(
        project_id=project.id, provider="PubChem", capability="compound_identity_resolution", query="Curcumin",
        status="failed", result_count=0, results=[], provenance={"failure_category": "provider_timeout", "failure": "prior historical run"},
    )
    db_session.add(previous)
    db_session.commit()
    previous_id = previous.id
    monkeypatch.setattr(
        router, "search_pubchem_compound",
        lambda _name: (_ for _ in ()).throw(HTTPException(status_code=status_code, detail=detail)),
    )

    current = router.discover_project_compound(project.id, db_session, owner)
    history = router.list_project_discoveries(project.id, db_session, owner)

    assert current.status == run_status
    assert current.provenance["failure_category"] == category
    assert len(history) == 2
    old = next(run for run in history if run.id == previous_id)
    assert old.provenance["failure"] == "prior historical run"


def _candidate_for_evidence_link(db_session, owner, project):
    project_row = db_session.get(RDPLMIProject, project.id)
    project_row.resolved_disease_identifier = "MONDO:0010679"
    project_row.resolved_disease_profile = {"preferred_name": "Duchenne muscular dystrophy", "synonyms": []}
    compound = CompoundRecord(user_id=owner.id, name="Evidence-linked compound", input_smiles="CCO", canonical_smiles="CCO",
                              source="manual", source_identifier="", descriptor_json={})
    db_session.add(compound)
    db_session.commit()
    return add_library_compound_candidate(
        project.id, RDPLMIShortlistLibraryCompound(compound_record_id=compound.id), db_session, owner,
    )["candidate"]


def _make_evidence_link_record(db_session, owner, **overrides):
    values = {
        "rare_disease_name": "Duchenne muscular dystrophy",
        "disease_identifier": "MONDO:0010679",
        "compound_name": "Evidence-linked compound",
        "smiles": "CCO",
        "target_gene_symbol": "DMD",
        "evidence_type": "in_vitro",
        "source_title": "Source with separately reviewed experimental evidence",
        "source_url": "https://example.org/evidence",
        "source_accession_or_doi": "10.1000/example",
        "evidence_summary": "An owner-entered evidence summary for linkage testing.",
        "limitations": "Test fixture only; not a biological or efficacy claim.",
    }
    values.update(overrides)
    return create_rdplmi_record(RDPLMIResearchRecord(**values), db_session, owner)


def test_disease_compound_evidence_link_requires_identity_anchors_and_persists_provenance(db_session):
    owner = make_user(db_session, "evidence-link-owner@example.org")
    project = create_project(make_project(), db_session, owner)
    candidate = _candidate_for_evidence_link(db_session, owner, project)
    record = _make_evidence_link_record(db_session, owner)
    payload = RDPLMIShortlistEvidenceLink(
        candidate_id=candidate["candidate_id"], record_id=record.id,
        relation_type="disease_compound_association",
        researcher_interpretation="Attach this source for manual disease and compound claim review.",
    )

    created = link_shortlist_candidate_evidence(project.id, payload, db_session, owner)
    repeated = link_shortlist_candidate_evidence(project.id, payload, db_session, owner)

    assert created["created"] is True
    assert created["evidence_link"]["identity_anchors"] == {"compound": "exact_smiles_string", "disease": "matching_identifier"}
    assert created["evidence_link"]["status"] == "attached_unverified_source_claim"
    assert created["evidence_link"]["source"]["accession_or_doi"] == "10.1000/example"
    assert repeated["created"] is False
    db_session.expire_all()
    persisted = list_project_shortlist(project.id, db_session, owner)["items"][0]
    assert persisted["evidence_links"][0]["record_id"] == record.id
    assert len(list_project_evidence(project.id, db_session, owner)) == 1


def test_compound_target_evidence_link_requires_approved_matching_target(db_session):
    owner = make_user(db_session, "target-evidence-link@example.org")
    project = create_project(make_project(), db_session, owner)
    candidate = _candidate_for_evidence_link(db_session, owner, project)
    run = RDPLMIDiscoveryRun(
        project_id=project.id, provider="Open Targets", capability="disease_target_associations", query="MONDO:0010679",
        status="completed", result_count=1, results=[{"target_id": "ENSG00000198947", "gene_symbol": "DMD"}], provenance={},
    )
    db_session.add(run)
    db_session.commit()
    review_project_target(project.id, RDPLMITargetReview(
        run_id=run.id, target_id="ENSG00000198947", classification="associated",
        intervention_direction="unknown", rationale="Review target evidence before compound activity linkage.",
        approved_for_structure_review=True,
    ), db_session, owner)
    record = _make_evidence_link_record(db_session, owner, rare_disease_name="Owner reviewed target assay", disease_identifier="", target_gene_symbol="DMD")
    payload = RDPLMIShortlistEvidenceLink(
        candidate_id=candidate["candidate_id"], record_id=record.id, relation_type="compound_target_activity",
        target_id="ENSG00000198947", researcher_interpretation="Link the record to the approved target for manual source review.",
    )
    result = link_shortlist_candidate_evidence(project.id, payload, db_session, owner)
    assert result["evidence_link"]["target"]["gene_symbol"] == "DMD"
    assert result["evidence_link"]["identity_anchors"]["disease"] == "different_name"

    wrong_target_record = _make_evidence_link_record(db_session, owner, target_gene_symbol="OTHER")
    with pytest.raises(HTTPException) as exc:
        link_shortlist_candidate_evidence(project.id, payload.model_copy(update={"record_id": wrong_target_record.id}), db_session, owner)
    assert exc.value.status_code == 409


def test_candidate_evidence_link_rejects_other_owner_and_identity_mismatch(db_session):
    owner = make_user(db_session, "evidence-link-private-owner@example.org")
    other = make_user(db_session, "evidence-link-private-other@example.org")
    project = create_project(make_project(), db_session, owner)
    candidate = _candidate_for_evidence_link(db_session, owner, project)
    private_record = _make_evidence_link_record(db_session, other)
    payload = RDPLMIShortlistEvidenceLink(
        candidate_id=candidate["candidate_id"], record_id=private_record.id,
        relation_type="disease_compound_association",
        researcher_interpretation="This private record must not cross owner boundaries.",
    )
    with pytest.raises(HTTPException) as exc:
        link_shortlist_candidate_evidence(project.id, payload, db_session, owner)
    assert exc.value.status_code == 404

    mismatch = _make_evidence_link_record(db_session, owner, smiles="CCN", compound_name="Evidence-linked compound")
    with pytest.raises(HTTPException) as exc:
        link_shortlist_candidate_evidence(project.id, payload.model_copy(update={"record_id": mismatch.id}), db_session, owner)
    assert exc.value.status_code == 409
