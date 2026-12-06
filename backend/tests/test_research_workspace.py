import json
import hashlib
from decimal import Decimal
from io import BytesIO
import os
import threading
from types import SimpleNamespace
import uuid
from zipfile import ZipFile
from xml.etree import ElementTree as ET
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from sqlalchemy.engine import make_url

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import CompoundRecord, DiscoveryCandidateReview, DockingJob, PhytochemicalActivity, PhytochemicalOccurrence, PhytochemicalRecord, RDPLMIRecord, ResearchAIRequest, ResearchEvidence, ResearchExperimentPlan, ResearchHypothesis, ResearchMessage, ResearchReport, ResearchSearch, ResearchSession, ResearchUsageQuota, User, VaccineProject
from app.routers.research import (
    _reserve_monthly_request,
    _owned_session,
    attach_compound_record,
    attach_phytochemical_record,
    attach_docking_job,
    attach_vaccine_analysis,
    attach_rdplmi_record,
    ask_research_assistant,
    create_session,
    export_session,
    literature_search,
    list_search_history,
    resolve_research_doi,
    create_research_hypothesis,
    create_experiment_plan,
    create_research_report,
    create_research_report_revision,
    export_research_report,
    WorkspaceResultTransferIn,
    create_workspace_result_transfer,
    resolve_workspace_result_transfer,
    list_research_hypotheses,
    list_experiment_plans,
    list_research_reports,
    list_pubmed_evidence_history,
    refresh_pubmed_evidence,
    refresh_crossref_evidence,
    list_research_ai_requests,
    review_research_hypothesis,
    review_experiment_plan,
    set_research_report_approval,
    update_research_message_feedback,
    delete_research_message_feedback,
    update_external_consent,
)
from app.schemas_research import DOIResolveRequest, LiteratureSearchRequest, ResearchAIRequestOut, ResearchConsentUpdate, ResearchExperimentPlanCreate, ResearchExperimentPlanDecision, ResearchHypothesisCreate, ResearchHypothesisDecision, ResearchMessageCreate, ResearchMessageFeedback, ResearchReportApproval, ResearchReportCreate, ResearchReportRevisionCreate, ResearchSessionCreate
from app.services import research_assistant
from app.services.literature import search_pubmed
from app.security import create_access_token
from app.services.research_docx import build_research_report_docx
from app.services.ai_costs import estimate_request_cost
from test_api_security import ASGIClient


def _has_isolated_stage2_postgres() -> bool:
    value = os.getenv("MOLIDOCK_TEST_POSTGRES_URL")
    if not value:
        return False
    try:
        url = make_url(value)
    except Exception:
        return False
    return url.database == "molidock_stage2_test" and url.host in {"127.0.0.1", "localhost", "::1"}


@pytest.fixture
def research_db(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'research.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        owner = User(email="research-owner@example.org", password_hash="test")
        other = User(email="research-other@example.org", password_hash="test")
        db.add_all([owner, other])
        db.commit()
        db.refresh(owner)
        db.refresh(other)
        yield db, owner, other
    engine.dispose()


@pytest.fixture
def research_api():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)

    def override_get_db():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        with ASGIClient() as client:
            yield client, sessions
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_research_api_requires_auth_and_hides_cross_user_sessions(research_api):
    client, sessions = research_api
    assert client.get("/research/provider-status").status_code == 401
    assert client.post("/research/sessions/invalid/attach-vaccine-project/invalid").status_code == 401
    with sessions() as db:
        owner = User(email="api-owner@example.org", password_hash="test")
        other = User(email="api-other@example.org", password_hash="test")
        db.add_all([owner, other])
        db.commit()
        owner_id, other_id = owner.id, other.id
    owner_headers = {"Authorization": f"Bearer {create_access_token(str(owner_id))}"}
    other_headers = {"Authorization": f"Bearer {create_access_token(str(other_id))}"}
    created = client.post("/research/sessions", json_body={"title": "Test session"}, headers=owner_headers)
    assert created.status_code == 201
    session_id = created.json()["id"]
    assert client.get(f"/research/sessions/{session_id}/messages", headers=other_headers).status_code == 404
    assert client.get("/research/sessions", headers=owner_headers).json()[0]["id"] == session_id


def test_vaccine_analysis_attachment_api_is_authenticated_owner_scoped_and_context_safe(research_api):
    client, sessions = research_api
    with sessions() as db:
        owner = User(email="vaccine-context-owner@example.org", password_hash="test")
        other = User(email="vaccine-context-other@example.org", password_hash="test")
        db.add_all([owner, other])
        db.commit()
        owner_id, other_id = owner.id, other.id
        sequence = "ACDEFGHIKLMNPQRSTVWY"
        project = VaccineProject(
            user_id=owner_id, name="Owned analysis", sequence=sequence, status="analyzed",
            config_json={}, result_json={
                "analysisProvenance": {"inputSequenceSha256": hashlib.sha256(sequence.encode("ascii")).hexdigest()},
                "candidates": [{"type": "mhc-i", "rankPercent": 0.5, "sequence": "ACDEFGHIK"}],
                "files": {"report": "C:/private/report.md"},
            },
        )
        db.add(project)
        db.commit()
        project_id = project.id
    owner_headers = {"Authorization": f"Bearer {create_access_token(str(owner_id))}"}
    other_headers = {"Authorization": f"Bearer {create_access_token(str(other_id))}"}
    created = client.post("/research/sessions", json_body={"title": "Sequence review"}, headers=owner_headers)
    session_id = created.json()["id"]

    assert client.post(f"/research/sessions/{session_id}/attach-vaccine-project/{project_id}").status_code == 401
    attached = client.post(
        f"/research/sessions/{session_id}/attach-vaccine-project/{project_id}", headers=owner_headers,
    )
    assert attached.status_code == 201
    assert "ACDEFGHIKLMNPQRSTVWY" not in attached.json()["snippet"]
    assert "ACDEFGHIK" not in attached.json()["snippet"]
    assert "C:/private" not in attached.json()["snippet"]
    assert client.post(
        f"/research/sessions/{session_id}/attach-vaccine-project/{project_id}", headers=other_headers,
    ).status_code == 404


def test_research_api_offline_conversation_and_usage_round_trip(research_api, monkeypatch):
    client, sessions = research_api
    with sessions() as db:
        user = User(email="offline-api@example.org", password_hash="test")
        db.add(user)
        db.commit()
        user_id = user.id
    headers = {"Authorization": f"Bearer {create_access_token(str(user_id))}"}
    monkeypatch.setattr("app.routers.research.get_settings", lambda: SimpleNamespace(
        ai_provider="offline", ai_base_url="", ai_api_key="", ai_model="", ai_timeout_seconds=2,
        ai_max_monthly_requests_free=25, ai_max_monthly_requests_pro=500, ai_max_monthly_requests_lab=2000,
    ))
    created = client.post("/research/sessions", json_body={"title": "Offline research"}, headers=headers)
    assert created.status_code == 201
    session_id = created.json()["id"]
    answer = client.post(
        f"/research/sessions/{session_id}/messages",
        json_body={"question": "Explain the limits of a docking score."},
        headers=headers,
    )
    assert answer.status_code == 201
    assert answer.json()["provider"] == "offline"
    messages = client.get(f"/research/sessions/{session_id}/messages", headers=headers)
    assert [message["role"] for message in messages.json()] == ["user", "assistant"]
    assistant_id = messages.json()[1]["id"]
    feedback = client.request(
        "PUT", f"/research/sessions/{session_id}/messages/{assistant_id}/feedback",
        json_body={"rating": "helpful", "comment": "Clear caveats."}, headers=headers,
    )
    assert feedback.status_code == 200
    assert feedback.json()["feedback_rating"] == "helpful"
    assert feedback.json()["feedback_comment"] == "Clear caveats."
    assert client.get(f"/research/sessions/{session_id}/messages", headers=headers).json()[1]["feedback_rating"] == "helpful"
    assert client.request(
        "DELETE", f"/research/sessions/{session_id}/messages/{assistant_id}/feedback", headers=headers,
    ).status_code == 204
    assert client.get(f"/research/sessions/{session_id}/messages", headers=headers).json()[1]["feedback_rating"] is None
    assert client.request(
        "PUT", f"/research/sessions/{session_id}/messages/{messages.json()[0]['id']}/feedback",
        json_body={"rating": "helpful"}, headers=headers,
    ).status_code == 404
    status = client.get("/research/provider-status", headers=headers)
    assert status.json()["monthly_requests_used"] == 1
    assert status.json()["monthly_request_limit"] == 25
    requests = client.get(f"/research/sessions/{session_id}/requests", headers=headers)
    assert len(requests.json()) == 1
    audit = requests.json()[0]
    assert audit["status"] == "succeeded"
    assert audit["provider"] == "offline" and audit["message_id"] == messages.json()[1]["id"]
    assert "question" not in audit and "content" not in audit


def test_research_session_is_owner_scoped(research_db):
    db, owner, other = research_db
    row = create_session(ResearchSessionCreate(title="Target review"), db, owner)
    assert row.external_data_consent is False
    assert _owned_session(db, owner, row.id).id == row.id
    with pytest.raises(HTTPException) as error:
        _owned_session(db, other, row.id)
    assert error.value.status_code == 404


def test_literature_search_requires_explicit_external_consent(research_db, monkeypatch):
    db, owner, _ = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    monkeypatch.setattr("app.routers.research.search_pubmed", lambda *_a, **_k: pytest.fail("must not call provider"))
    with pytest.raises(HTTPException) as error:
        literature_search(row.id, LiteratureSearchRequest(query="kinase inhibitor"), db, owner)
    assert error.value.status_code == 409


def test_literature_search_saves_deduplicated_evidence_and_query_history(research_db, monkeypatch):
    db, owner, _ = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    monkeypatch.setattr("app.routers.research.get_settings", lambda: SimpleNamespace(ai_provider="offline", ai_base_url="", ai_model=""))
    update_external_consent(row.id, ResearchConsentUpdate(allow_external_data=True), db, owner)
    calls = []
    def fake_search(query, limit, year_from=None, year_to=None, organism=None, disease=None, compound=None, target=None):
        calls.append((query, limit, year_from, year_to, organism, disease, compound, target))
        return [{
        "source_identifier": "10001", "title": "Source title", "url": "https://pubmed.ncbi.nlm.nih.gov/10001/",
        "year": 2025, "snippet": "Abstract text", "metadata": {"full_text_ingested": False},
    }]
    monkeypatch.setattr("app.routers.research.search_pubmed", fake_search)
    payload = LiteratureSearchRequest(
        query="target query", year_from=2020, year_to=2025, organism="Homo sapiens",
        disease="breast neoplasms", compound="gefitinib", target="EGFR",
    )
    first = literature_search(row.id, payload, db, owner)
    again = literature_search(row.id, payload, db, owner)
    assert first[0].id == again[0].id
    assert again[0].metadata_json["molidock_retrieval_history"][0]["title"] == "Source title"
    assert len(again[0].metadata_json["molidock_retrieval_history"][0]["content_sha256"]) == 64
    assert calls == [
        ("target query", 10, 2020, 2025, "Homo sapiens", "breast neoplasms", "gefitinib", "EGFR"),
        ("target query", 10, 2020, 2025, "Homo sapiens", "breast neoplasms", "gefitinib", "EGFR"),
    ]
    history = list_search_history(row.id, db, owner)
    assert len(history) == 2
    assert history[0].query == (
        '(target query) AND "Homo sapiens"[Organism] AND "breast neoplasms"[MeSH Terms] '
        'AND "gefitinib"[Substance Name] AND "EGFR"[Title/Abstract] AND (2020:2025[dp])'
    )
    assert history[0].result_identifiers == ["10001"]


def test_crossref_doi_resolution_requires_consent_and_persists_deduplicated_metadata(research_db, monkeypatch):
    db, owner, _ = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    payload = DOIResolveRequest(doi="https://doi.org/10.1234/example.1")
    with pytest.raises(HTTPException) as error:
        resolve_research_doi(row.id, payload, db, owner)
    assert error.value.status_code == 409
    monkeypatch.setattr("app.routers.research.resolve_doi", lambda doi: {
        "source_identifier": "10.1234/example.1", "title": "A paper", "url": "https://doi.org/10.1234/example.1",
        "year": 2024, "snippet": "", "metadata": {"source": "Crossref", "authors": ["A Author"], "full_text_ingested": False},
    })
    update_external_consent(row.id, ResearchConsentUpdate(allow_external_data=True), db, owner)
    first = resolve_research_doi(row.id, payload, db, owner)
    second = resolve_research_doi(row.id, payload, db, owner)
    assert first.id == second.id
    assert first.source == "Crossref"
    assert first.snippet == ""
    history = list_search_history(row.id, db, owner)
    assert len(history) == 2
    assert history[0].source == "Crossref"


def test_crossref_doi_api_auth_consent_and_evidence_round_trip(research_api, monkeypatch):
    client, sessions = research_api
    assert client.post("/research/sessions/invalid/resolve-doi", json_body={"doi": "10.1234/test"}).status_code == 401
    with sessions() as db:
        user = User(email="crossref-api@example.org", password_hash="test")
        db.add(user)
        db.commit()
        user_id = user.id
    headers = {"Authorization": f"Bearer {create_access_token(str(user_id))}"}
    session = client.post("/research/sessions", json_body={"title": "DOI lookup"}, headers=headers)
    session_id = session.json()["id"]
    monkeypatch.setattr("app.routers.research.resolve_doi", lambda _doi: {
        "source_identifier": "10.1234/test", "title": "Crossref result", "url": "https://doi.org/10.1234/test",
        "year": 2025, "snippet": "", "metadata": {"source": "Crossref", "full_text_ingested": False},
    })
    endpoint = f"/research/sessions/{session_id}/resolve-doi"
    assert client.post(endpoint, json_body={"doi": "10.1234/test"}, headers=headers).status_code == 409
    consent = client.request(
        "PATCH", f"/research/sessions/{session_id}/consent",
        json_body={"allow_external_data": True}, headers=headers,
    )
    assert consent.status_code == 200
    response = client.post(endpoint, json_body={"doi": "10.1234/test"}, headers=headers)
    assert response.status_code == 201
    assert response.json()["source"] == "Crossref"
    assert response.json()["source_identifier"] == "10.1234/test"
    evidence = client.get(f"/research/sessions/{session_id}/evidence", headers=headers)
    assert [row["source"] for row in evidence.json()] == ["Crossref"]
    evidence_id = evidence.json()[0]["id"]
    refreshed = client.post(
        f"/research/sessions/{session_id}/evidence/{evidence_id}/doi-refresh", headers=headers,
    )
    assert refreshed.status_code == 200
    assert refreshed.json()["title"] == "Crossref result"
    versions = client.get(
        f"/research/sessions/{session_id}/evidence/{evidence_id}/history", headers=headers,
    )
    assert versions.status_code == 200 and len(versions.json()) == 1


def test_crossref_service_validates_doi_and_metadata(monkeypatch):
    from app.services.crossref import resolve_doi

    with pytest.raises(ValueError, match="DOI is invalid"):
        resolve_doi("https://attacker.invalid/works/10.1234/x")

    class Response:
        headers = {}
        encoding = "utf-8"

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size):
            body = {"message": {
                "DOI": "10.1234/example.1", "title": ["Paper title"],
                "author": [{"given": "A", "family": "Author"}],
                "published-online": {"date-parts": [[2024, 2, 1]]},
                "container-title": ["Journal"], "publisher": "Publisher",
                "abstract": "Must not be ingested",
            }}
            yield json.dumps(body).encode()

        def close(self):
            pass

    class Client:
        def get(self, url, **kwargs):
            assert url == "https://api.crossref.org/works/10.1234%2Fexample.1"
            assert kwargs["timeout"] > 0
            return Response()

    monkeypatch.setattr("app.services.crossref.get_settings", lambda: SimpleNamespace(ncbi_timeout_seconds=5))
    result = resolve_doi("10.1234/example.1", http_client=Client())
    assert result["year"] == 2024
    assert result["metadata"]["authors"] == ["A Author"]
    assert result["snippet"] == ""
    assert "abstract" not in result["metadata"]


def test_offline_assistant_persists_both_messages_and_never_claims_generation(research_db, monkeypatch):
    db, owner, _ = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    monkeypatch.setattr("app.routers.research.get_settings", lambda: SimpleNamespace(
        ai_provider="offline", ai_base_url="", ai_api_key="", ai_model="", ai_timeout_seconds=2,
        ai_max_monthly_requests_free=25, ai_max_monthly_requests_pro=500, ai_max_monthly_requests_lab=2000,
    ))
    answer = ask_research_assistant(row.id, ResearchMessageCreate(question="What does this docking score mean?"), db, owner)
    assert answer.provider == "offline"
    assert "no generative model was called" in answer.content
    messages = db.execute(select(ResearchMessage).where(ResearchMessage.session_id == row.id)).scalars().all()
    assert [message.role for message in messages] == ["user", "assistant"]


def test_response_feedback_is_owner_scoped_editable_and_not_provider_context(research_db, monkeypatch):
    db, owner, other = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    user_message = ResearchMessage(session_id=row.id, user_id=owner.id, role="user", content="Question")
    assistant_message = ResearchMessage(session_id=row.id, user_id=owner.id, role="assistant", content="Answer")
    db.add_all([user_message, assistant_message])
    db.commit()

    saved = update_research_message_feedback(
        row.id, assistant_message.id,
        ResearchMessageFeedback(rating="unhelpful", comment="  Missing uncertainty  "), db, owner,
    )
    assert saved.feedback_rating == "unhelpful"
    assert saved.feedback_comment == "Missing uncertainty"
    assert saved.feedback_updated_at is not None
    with pytest.raises(HTTPException) as wrong_owner:
        update_research_message_feedback(
            row.id, assistant_message.id, ResearchMessageFeedback(rating="helpful"), db, other,
        )
    assert wrong_owner.value.status_code == 404
    with pytest.raises(HTTPException) as user_message_feedback:
        update_research_message_feedback(
            row.id, user_message.id, ResearchMessageFeedback(rating="helpful"), db, owner,
        )
    assert user_message_feedback.value.status_code == 404

    monkeypatch.setattr("app.routers.research.get_settings", lambda: SimpleNamespace(
        ai_provider="offline", ai_base_url="", ai_api_key="", ai_model="", ai_timeout_seconds=2,
        ai_max_monthly_requests_free=25, ai_max_monthly_requests_pro=500, ai_max_monthly_requests_lab=2000,
    ))
    observed = {}

    def capture_context(question, evidence, history, settings, **kwargs):
        observed["history"] = history
        return {"answer": "A new answer.", "provider": "offline", "model": "", "input_tokens": None,
                "output_tokens": None, "evidence_ids": []}

    monkeypatch.setattr("app.routers.research.generate_answer", capture_context)
    ask_research_assistant(row.id, ResearchMessageCreate(question="Follow up"), db, owner)
    assert observed["history"] == [
        {"role": "user", "content": "Question"},
        {"role": "assistant", "content": "Answer"},
    ]
    assert "Missing uncertainty" not in repr(observed["history"])
    delete_research_message_feedback(row.id, assistant_message.id, db, owner)
    assert assistant_message.feedback_rating is None and assistant_message.feedback_comment is None


def test_response_feedback_schema_restricts_rating_and_comment_size():
    with pytest.raises(ValidationError):
        ResearchMessageFeedback(rating="excellent")
    with pytest.raises(ValidationError):
        ResearchMessageFeedback(rating="helpful", comment="x" * 1001)


def test_assistant_context_can_retrieve_older_relevant_evidence(research_db, monkeypatch):
    db, owner, _ = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    monkeypatch.setattr("app.routers.research.get_settings", lambda: SimpleNamespace(
        ai_provider="offline", ai_base_url="", ai_api_key="", ai_model="", ai_timeout_seconds=2,
        ai_max_monthly_requests_free=25, ai_max_monthly_requests_pro=500, ai_max_monthly_requests_lab=2000,
    ))
    now = datetime.now(timezone.utc)
    records = [
        ResearchEvidence(
            session_id=row.id, user_id=owner.id, source="PubMed",
            source_identifier=f"unrelated-{index}", title="General clinical overview",
            url="https://pubmed.ncbi.nlm.nih.gov/123/", year=2025,
            snippet="An unrelated treatment overview.", retrieved_at=now - timedelta(days=index),
        )
        for index in range(11)
    ]
    records.append(ResearchEvidence(
        session_id=row.id, user_id=owner.id, source="PubMed", source_identifier="relevant-old",
        title="Kinase inhibitor selectivity profile", url="https://pubmed.ncbi.nlm.nih.gov/456/",
        year=2018, snippet="Biochemical activity against kinase targets.",
        retrieved_at=now - timedelta(days=100),
    ))
    db.add_all(records)
    db.commit()

    answer = ask_research_assistant(
        row.id, ResearchMessageCreate(question="Compare kinase inhibitor selectivity"), db, owner,
    )

    assert "relevant-old" in answer.content


def test_ai_cost_estimate_requires_known_token_counts_and_explicit_rates():
    assert estimate_request_cost(1000, 2000, Decimal("2.5"), Decimal("10")) == Decimal("0.02250000")
    assert estimate_request_cost(0, 0, Decimal("2.5"), Decimal("10")) == Decimal("0E-8")
    assert estimate_request_cost(1000, 2000, None, Decimal("10")) is None
    assert estimate_request_cost(True, 2000, Decimal("2.5"), Decimal("10")) is None
    assert estimate_request_cost(1_000_001, 0, Decimal("2.5"), Decimal("10")) is None


def test_configured_ai_cost_rates_are_snapshotted_with_privacy_minimized_usage(research_db, monkeypatch):
    db, owner, _ = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    settings = SimpleNamespace(
        ai_provider="openai_compatible", ai_base_url="https://provider.example/v1", ai_api_key="server-only",
        ai_model="test-model", ai_timeout_seconds=2,
        ai_cost_input_usd_per_million_tokens=Decimal("2.500000"),
        ai_cost_output_usd_per_million_tokens=Decimal("10.000000"),
        ai_max_monthly_requests_free=25, ai_max_monthly_requests_pro=500, ai_max_monthly_requests_lab=2000,
    )
    row.external_data_consent = True
    row.external_consent_provider = research_assistant.consent_scope(settings)
    db.commit()
    monkeypatch.setattr("app.routers.research.get_settings", lambda: settings)
    monkeypatch.setattr("app.routers.research.generate_answer", lambda *_args, **_kwargs: {
        "answer": "A cautious interpretation.", "evidence_ids": [], "provider": "openai_compatible",
        "model": "test-model", "input_tokens": 1000, "output_tokens": 2000,
    })
    ask_research_assistant(row.id, ResearchMessageCreate(question="Explain cautiously."), db, owner)
    audits = list_research_ai_requests(row.id, db, owner)
    assert len(audits) == 1
    audit = ResearchAIRequestOut.model_validate(audits[0])
    assert audit.input_rate_usd_per_million == Decimal("2.500000")
    assert audit.output_rate_usd_per_million == Decimal("10.000000")
    assert audit.estimated_cost_usd == Decimal("0.02250000")
    assert "server-only" not in audit.model


def test_provider_usage_remains_audited_when_conversation_persistence_fails(research_db, monkeypatch):
    db, owner, _ = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    settings = SimpleNamespace(
        ai_provider="openai_compatible", ai_base_url="https://provider.example/v1", ai_api_key="server-only",
        ai_model="test-model", ai_timeout_seconds=2,
        ai_cost_input_usd_per_million_tokens=Decimal("2.500000"),
        ai_cost_output_usd_per_million_tokens=Decimal("10.000000"),
        ai_max_monthly_requests_free=25, ai_max_monthly_requests_pro=500, ai_max_monthly_requests_lab=2000,
    )
    row.external_data_consent = True
    row.external_consent_provider = research_assistant.consent_scope(settings)
    db.commit()
    monkeypatch.setattr("app.routers.research.get_settings", lambda: settings)
    monkeypatch.setattr("app.routers.research.generate_answer", lambda *_args, **_kwargs: {
        "answer": "Provider completed before persistence failed.", "evidence_ids": [], "provider": "openai_compatible",
        "model": "test-model", "input_tokens": 1000, "output_tokens": 2000,
    })
    original_commit = db.commit
    commit_count = 0
    def fail_conversation_commit():
        nonlocal commit_count
        commit_count += 1
        if commit_count == 3:
            raise RuntimeError("simulated conversation write failure")
        return original_commit()
    monkeypatch.setattr(db, "commit", fail_conversation_commit)

    with pytest.raises(HTTPException) as error:
        ask_research_assistant(row.id, ResearchMessageCreate(question="Calculate request usage."), db, owner)
    assert error.value.status_code == 500
    audit = db.execute(select(ResearchAIRequest).where(
        ResearchAIRequest.session_id == row.id, ResearchAIRequest.user_id == owner.id,
    )).scalar_one()
    assert audit.status == "persistence_failed"
    assert audit.input_tokens == 1000 and audit.output_tokens == 2000
    assert audit.estimated_cost_usd == Decimal("0.02250000")
    assert db.execute(select(ResearchMessage).where(ResearchMessage.session_id == row.id)).scalars().all() == []


def test_research_monthly_quota_blocks_without_provider_call(research_db, monkeypatch):
    db, owner, _ = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    monkeypatch.setattr("app.routers.research.get_settings", lambda: SimpleNamespace(
        ai_provider="offline", ai_base_url="", ai_api_key="", ai_model="", ai_timeout_seconds=2,
        ai_max_monthly_requests_free=0, ai_max_monthly_requests_pro=0, ai_max_monthly_requests_lab=0,
    ))
    with pytest.raises(HTTPException) as error:
        ask_research_assistant(row.id, ResearchMessageCreate(question="question"), db, owner)
    assert error.value.status_code == 429
    audit = db.execute(select(ResearchAIRequest).where(
        ResearchAIRequest.session_id == row.id, ResearchAIRequest.user_id == owner.id,
    )).scalar_one()
    assert audit.status == "quota_rejected" and audit.error_code == "quota_exceeded"
    assert audit.input_tokens is None and audit.output_tokens is None


def test_pubmed_refresh_requires_consent_and_keeps_bounded_timestamped_versions(research_db, monkeypatch):
    db, owner, other = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    old_time = datetime.now(timezone.utc) - timedelta(days=30)
    evidence = ResearchEvidence(
        session_id=row.id, user_id=owner.id, source="PubMed", source_identifier="12345",
        title="Older title", url="https://pubmed.ncbi.nlm.nih.gov/12345/", year=2020,
        snippet="Older abstract.", metadata_json={"authors": ["First Author"]}, retrieved_at=old_time,
    )
    db.add(evidence)
    db.commit()
    called = []

    def refreshed(query, *, limit):
        called.append((query, limit))
        return [{
            "source_identifier": "12345", "title": "Updated title",
            "url": "https://pubmed.ncbi.nlm.nih.gov/12345/", "year": 2024,
            "snippet": "Updated abstract.", "metadata": {"authors": ["New Author"]},
        }]

    monkeypatch.setattr("app.routers.research.search_pubmed", refreshed)
    with pytest.raises(HTTPException) as no_consent:
        refresh_pubmed_evidence(row.id, evidence.id, db, owner)
    assert no_consent.value.status_code == 409 and called == []

    row.external_data_consent = True
    db.commit()
    updated = refresh_pubmed_evidence(row.id, evidence.id, db, owner)
    assert called == [("12345[uid]", 1)]
    assert updated.title == "Updated title" and updated.year == 2024
    assert updated.snippet == "Updated abstract." and updated.retrieved_at is not None
    refreshed_at = updated.retrieved_at.replace(tzinfo=timezone.utc) if updated.retrieved_at.tzinfo is None else updated.retrieved_at
    assert refreshed_at > old_time
    history = updated.metadata_json["molidock_retrieval_history"]
    assert len(history) == 1
    assert history[0]["title"] == "Older title" and history[0]["snippet"] == "Older abstract."
    assert history[0]["retrieved_at"] == old_time.isoformat()
    assert len(history[0]["content_sha256"]) == 64
    for _ in range(10):
        refresh_pubmed_evidence(row.id, evidence.id, db, owner)
    db.refresh(evidence)
    assert len(evidence.metadata_json["molidock_retrieval_history"]) == 10
    prior_versions = list_pubmed_evidence_history(row.id, evidence.id, db, owner)
    assert len(prior_versions) == 10
    assert prior_versions[0].title == "Updated title"
    assert len(prior_versions[0].content_sha256) == 64
    with pytest.raises(HTTPException) as foreign_history:
        list_pubmed_evidence_history(row.id, evidence.id, db, other)
    assert foreign_history.value.status_code == 404
    search_rows = db.execute(select(ResearchSearch).where(ResearchSearch.session_id == row.id)).scalars().all()
    assert len(search_rows) == 11
    assert all(item.query == "12345[uid]" and item.result_identifiers == ["12345"] for item in search_rows)

    with pytest.raises(HTTPException) as foreign:
        refresh_pubmed_evidence(row.id, evidence.id, db, other)
    assert foreign.value.status_code == 404
    non_pubmed = ResearchEvidence(
        session_id=row.id, user_id=owner.id, source="Crossref", source_identifier="10.1234/example",
        title="Citation", url="https://doi.org/10.1234/example", year=2024, snippet="", metadata_json={},
    )
    db.add(non_pubmed)
    db.commit()
    with pytest.raises(HTTPException) as unsupported_source:
        refresh_pubmed_evidence(row.id, non_pubmed.id, db, owner)
    assert unsupported_source.value.status_code == 404


def test_crossref_refresh_is_consented_owned_and_retains_bounded_history(research_db, monkeypatch):
    db, owner, other = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    evidence = ResearchEvidence(
        session_id=row.id, user_id=owner.id, source="Crossref", source_identifier="10.1234/example",
        title="Old citation", url="https://doi.org/10.1234/example", year=2020,
        snippet="", metadata_json={"authors": ["Old Author"], "journal": "Old Journal", "publisher": "Old Publisher"},
        retrieved_at=datetime.now(timezone.utc) - timedelta(days=10),
    )
    db.add(evidence)
    db.commit()
    calls = []
    def refreshed(doi):
        calls.append(doi)
        return {
            "source_identifier": doi, "title": "Updated citation",
            "url": "https://doi.org/10.1234/example", "year": 2024,
            "metadata": {"authors": ["New Author"]},
        }
    monkeypatch.setattr("app.routers.research.resolve_doi", refreshed)
    with pytest.raises(HTTPException) as no_consent:
        refresh_crossref_evidence(row.id, evidence.id, db, owner)
    assert no_consent.value.status_code == 409 and calls == []
    row.external_data_consent = True
    db.commit()
    with pytest.raises(HTTPException) as foreign:
        refresh_crossref_evidence(row.id, evidence.id, db, other)
    assert foreign.value.status_code == 404 and calls == []

    updated = refresh_crossref_evidence(row.id, evidence.id, db, owner)
    assert calls == ["10.1234/example"]
    assert updated.title == "Updated citation" and updated.year == 2024
    versions = updated.metadata_json["molidock_retrieval_history"]
    assert len(versions) == 1 and versions[0]["title"] == "Old citation"
    assert versions[0]["snippet"] == "" and len(versions[0]["content_sha256"]) == 64
    assert versions[0]["citation_metadata"] == {
        "authors": ["Old Author"], "journal": "Old Journal", "publisher": "Old Publisher",
    }
    history = list_pubmed_evidence_history(row.id, evidence.id, db, owner)
    assert len(history) == 1 and history[0].title == "Old citation"


def test_crossref_refresh_rejects_mismatched_doi_without_mutation(research_db, monkeypatch):
    db, owner, _ = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    row.external_data_consent = True
    evidence = ResearchEvidence(
        session_id=row.id, user_id=owner.id, source="Crossref", source_identifier="10.1234/example",
        title="Preserve this", url="https://doi.org/10.1234/example", year=2021,
        snippet="", metadata_json={"authors": ["Original"]},
    )
    db.add(evidence)
    db.commit()
    monkeypatch.setattr("app.routers.research.resolve_doi", lambda _doi: {
        "source_identifier": "10.9999/other", "title": "Wrong DOI", "url": "https://doi.org/10.9999/other",
        "year": 2024, "metadata": {},
    })
    with pytest.raises(HTTPException) as mismatch:
        refresh_crossref_evidence(row.id, evidence.id, db, owner)
    assert mismatch.value.status_code == 502
    db.refresh(evidence)
    assert evidence.title == "Preserve this" and evidence.metadata_json == {"authors": ["Original"]}


def test_pubmed_refresh_rejects_mismatched_or_invalid_results_without_mutation(research_db, monkeypatch):
    db, owner, _ = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    row.external_data_consent = True
    evidence = ResearchEvidence(
        session_id=row.id, user_id=owner.id, source="PubMed", source_identifier="98765",
        title="Preserve this", url="https://pubmed.ncbi.nlm.nih.gov/98765/", year=2021,
        snippet="Original abstract", metadata_json={"authors": ["Original"]},
    )
    db.add(evidence)
    db.commit()
    monkeypatch.setattr("app.routers.research.search_pubmed", lambda *_args, **_kwargs: [{
        "source_identifier": "98766", "title": "Wrong record",
        "url": "https://pubmed.ncbi.nlm.nih.gov/98766/", "year": 2024,
        "snippet": "Wrong abstract", "metadata": {},
    }])
    with pytest.raises(HTTPException) as mismatch:
        refresh_pubmed_evidence(row.id, evidence.id, db, owner)
    assert mismatch.value.status_code == 502
    db.refresh(evidence)
    assert evidence.title == "Preserve this" and evidence.snippet == "Original abstract"
    assert evidence.metadata_json == {"authors": ["Original"]}

    monkeypatch.setattr("app.routers.research.search_pubmed", lambda *_args, **_kwargs: [{
        "source_identifier": "98765", "title": "Bad URL",
        "url": "https://attacker.example/", "year": 2024, "snippet": "Bad", "metadata": {},
    }])
    with pytest.raises(HTTPException) as malformed:
        refresh_pubmed_evidence(row.id, evidence.id, db, owner)
    assert malformed.value.status_code == 502
    db.refresh(evidence)
    assert evidence.title == "Preserve this" and evidence.retrieved_at is not None


def test_ai_request_ledger_records_consent_and_provider_failures_without_prompt(monkeypatch, research_db):
    db, owner, _ = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    settings = SimpleNamespace(
        ai_provider="openai_compatible", ai_base_url="https://provider.example/v1", ai_api_key="server-only",
        ai_model="test-model", ai_timeout_seconds=2,
        ai_max_monthly_requests_free=25, ai_max_monthly_requests_pro=500, ai_max_monthly_requests_lab=2000,
    )
    monkeypatch.setattr("app.routers.research.get_settings", lambda: settings)
    with pytest.raises(HTTPException) as error:
        ask_research_assistant(row.id, ResearchMessageCreate(question="private question"), db, owner)
    assert error.value.status_code == 503
    audit = db.execute(select(ResearchAIRequest).where(
        ResearchAIRequest.session_id == row.id, ResearchAIRequest.user_id == owner.id,
    )).scalar_one()
    assert audit.status == "consent_rejected"
    assert "private question" not in repr(audit)

    update_external_consent(row.id, ResearchConsentUpdate(allow_external_data=True), db, owner)
    monkeypatch.setattr(
        "app.routers.research.generate_answer",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(research_assistant.ResearchProviderError("provider response contained private detail")),
    )
    with pytest.raises(HTTPException) as error:
        ask_research_assistant(row.id, ResearchMessageCreate(question="private question"), db, owner)
    assert error.value.status_code == 502
    records = db.execute(select(ResearchAIRequest).where(
        ResearchAIRequest.session_id == row.id, ResearchAIRequest.user_id == owner.id,
    ).order_by(ResearchAIRequest.created_at)).scalars().all()
    assert [item.status for item in records] == ["consent_rejected", "failed"]
    assert records[1].error_code == "invalid_provider_response"
    assert "private detail" not in repr(records[1])


def test_rdplmi_attachment_preserves_disease_first_source_context_without_structure(research_db):
    db, owner, other = research_db
    session = create_session(ResearchSessionCreate(), db, owner)
    record = RDPLMIRecord(
        user_id=owner.id, knowledge_system="IKS", rare_disease_name="Rare disease X",
        disease_identifier="MONDO:0000001", botanical_name="Plantus example",
        plant_part="leaf", traditional_preparation="aqueous extract",
        knowledge_context="Owner documented this traditional context.", compound_name="Compound Y",
        pubchem_cid=12345, smiles="CCO", target_gene_symbol="GENE1", target_uniprot_id="P12345",
        structure_pdb_id="1ABC", evidence_type="traditional_knowledge_documentation",
        source_title="Source record", source_url="https://example.org/source", source_accession_or_doi="10.1234/source",
        evidence_summary="The source describes a historical use; it does not establish efficacy.",
        limitations="No experimental target evidence was supplied.",
    )
    record.knowledge_context = "K" * 1000
    record.evidence_summary = "Source finding. " + "S" * 1200
    record.limitations = "No experimental target evidence was supplied. " + "L" * 700
    db.add(record)
    db.commit()

    attached = attach_rdplmi_record(session.id, record.id, db, owner)
    repeated = attach_rdplmi_record(session.id, record.id, db, owner)
    assert repeated.id == attached.id
    assert len(attached.snippet) <= 2400
    for term in ("Rare disease X", "MONDO:0000001", "Plantus example", "aqueous extract", "Compound Y", "GENE1", "Source record", "No experimental target evidence", "Source finding"):
        assert term in attached.snippet
    assert attached.metadata_json["botanical_name"] == "Plantus example"
    assert attached.metadata_json["target_uniprot_id"] == "P12345"
    assert attached.metadata_json["smiles_attached"] is False
    assert "CCO" not in attached.snippet
    with pytest.raises(HTTPException) as foreign:
        attach_rdplmi_record(session.id, record.id, db, other)
    assert foreign.value.status_code == 404


def test_docking_attachment_is_owner_scoped_and_excludes_private_paths(research_db):
    db, owner, other = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    job = DockingJob(
        user_id=other.id, protein_name="Protein", ligand_name="Ligand", work_dir="C:/private/jobs",
        result_json={"modes": [{"affinity_kcal_mol": -7.2}], "pose_path": "C:/private/pose.pdbqt"},
    )
    db.add(job)
    db.commit()
    with pytest.raises(HTTPException) as error:
        attach_docking_job(row.id, job.id, db, owner)
    assert error.value.status_code == 404


def test_compound_attachment_is_owner_scoped_and_carries_only_rdkit_properties(research_db):
    db, owner, other = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    compound = CompoundRecord(
        user_id=owner.id, name="Ethanol", input_smiles="CCO", canonical_smiles="CCO",
        source="manual", source_identifier="", descriptor_json={
            "molecular_formula": "C2H6O", "molecular_weight_g_mol": 46.07, "logp": -0.001,
        },
    )
    db.add(compound)
    db.commit()
    attached = attach_compound_record(row.id, compound.id, db, owner)
    assert attached.source_identifier == f"compound:{compound.id}"
    assert "46.07" in attached.snippet
    assert "input_smiles" not in attached.snippet
    summary = json.loads(attached.snippet)
    assert summary["heuristic_admet_status"] == "computed"
    assert summary["heuristic_admet"]["method"].startswith("RDKit molecular descriptors")
    assert "smiles" not in summary["heuristic_admet"]
    assert "not a clinical or toxicology conclusion" in " ".join(summary["heuristic_admet"]["notes"])
    with pytest.raises(HTTPException) as error:
        attach_compound_record(row.id, compound.id, db, other)
    assert error.value.status_code == 404


def test_workspace_result_transfer_is_owner_scoped_compatible_idempotent_and_stale_aware(research_db):
    db, owner, other = research_db
    session = create_session(ResearchSessionCreate(title="transfer fixture"), db, owner)
    candidate = DiscoveryCandidateReview(
        user_id=owner.id,
        stage="hit",
        structure_name="direct input fixture",
        structure_input="CCO",
        structure_format="smiles",
        structure_validation_status="unverified",
        decision="accepted",
        evidence_class="researcher_assessment",
        evidence_reference="fixture:test-only",
        evidence_summary="Isolated transfer API test fixture, not a scientific result.",
        criteria_json={},
        rationale="Testing owner-scoped handoff persistence only.",
        provenance_json={"structure_sha256": hashlib.sha256(b"CCO").hexdigest()},
    )
    db.add(candidate)
    db.commit()
    payload = WorkspaceResultTransferIn(
        source_workspace="discovery", source_module="hits", result_type="candidate_review",
        result_id=candidate.id, target_workspace="discovery", target_module="leads",
    )
    created = create_workspace_result_transfer(session.id, payload, db, owner)
    assert created["created"] is True
    assert created["evidence"]["source"] == "MoliDockPro"
    assert created["metadata"]["source_sha256"]
    duplicate = create_workspace_result_transfer(session.id, payload, db, owner)
    assert duplicate["created"] is False
    assert duplicate["transfer_id"] == created["transfer_id"]

    resolved = resolve_workspace_result_transfer(session.id, created["transfer_id"], db, owner)
    assert resolved["stale_source"] is False
    assert resolved["result"]["structure_input"] == "CCO"
    assert resolved["target_module"] == "leads"

    incompatible = payload.model_copy(update={"target_module": "optimization"})
    with pytest.raises(HTTPException) as exc:
        create_workspace_result_transfer(session.id, incompatible, db, owner)
    assert exc.value.status_code == 422

    with pytest.raises(HTTPException) as exc:
        resolve_workspace_result_transfer(session.id, created["transfer_id"], db, other)
    assert exc.value.status_code == 404

    candidate.structure_input = "CCN"
    db.commit()
    stale = resolve_workspace_result_transfer(session.id, created["transfer_id"], db, owner)
    assert stale["stale_source"] is True
    assert stale["result"] is None


def test_compound_attachment_remains_available_when_rdkit_admet_is_unavailable(research_db, monkeypatch):
    db, owner, _ = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    compound = CompoundRecord(
        user_id=owner.id, name="Ethanol", input_smiles="CCO", canonical_smiles="CCO",
        source="manual", source_identifier="", descriptor_json={},
    )
    db.add(compound)
    db.commit()
    monkeypatch.setattr(
        "app.routers.research.predict_admet",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(HTTPException(status_code=503, detail="unavailable")),
    )

    attached = attach_compound_record(row.id, compound.id, db, owner)
    summary = json.loads(attached.snippet)
    assert summary["heuristic_admet"] is None
    assert summary["heuristic_admet_status"] == "unavailable; no prediction is asserted"


def test_phytochemical_attachment_requires_redistribution_clearance_and_is_ai_contextual(research_db):
    db, owner, other = research_db
    session = create_session(ResearchSessionCreate(), db, owner)
    record = PhytochemicalRecord(
        name="COCONUT sample compound", canonical_smiles="C[C@H](O)C", inchikey="KEY-A",
        molecular_formula="C4H10O", provider="COCONUT", provider_record_id="CNP-TEST",
        provider_version="2026-11", license_id="CC0-1.0", commercial_use=True,
        redistribution_allowed=True, attribution="COCONUT 2026-11", provenance_json={"source_url": "https://coconut.naturalproducts.net/compound/CNP-TEST"},
    )
    blocked = PhytochemicalRecord(
        name="Restricted record", provider="PubChem", provider_record_id="CID-PRIVATE",
        license_id="needs-review", commercial_use=False, redistribution_allowed=False,
    )
    db.add_all([record, blocked]); db.flush()
    db.add(PhytochemicalOccurrence(record_id=record.id, botanical_name="Curcuma longa", taxon_id="123",
        plant_part="rhizome", geographic_context="", evidence_reference="USDA reference 1", provider="USDA_DUKE",
        provider_occurrence_id="1:1", provenance_json={"source_row": 1}))
    db.add(PhytochemicalActivity(record_id=record.id, provider="USDA_DUKE", provider_activity_id="A1",
        activity_name="source-reported activity", dosage_or_observation="reported observation",
        evidence_reference="Unresolved raw code 2", evidence_status="provider_reported",
        provenance_json={"reference_resolved": False}))
    db.commit()
    attached = attach_phytochemical_record(session.id, record.id, db, owner)
    assert attached.source == "MoliDock Pro Phytochemical"
    assert attached.source_identifier == f"phytochemical:{record.id}"
    summary = json.loads(attached.snippet)
    assert summary["license_id"] == "CC0-1.0"
    assert summary["source_reported_occurrences"][0]["botanical_name"] == "Curcuma longa"
    assert summary["source_reported_activities"][0]["activity_name"] == "source-reported activity"
    assert summary["source_reported_activities"][0]["provenance"]["reference_resolved"] is False
    assert "not inferred" in summary["scientific_limitations"]
    context = research_assistant.build_provider_context("Curcumin evidence", [{"id": attached.id, "source": attached.source,
        "source_identifier": attached.source_identifier, "title": attached.title, "snippet": attached.snippet}], [])
    assert "source_backed_phytochemical_catalog_identity" in context
    assert "MoliDock Pro Phytochemical" in context
    duplicate = attach_phytochemical_record(session.id, record.id, db, owner)
    assert duplicate.id == attached.id
    with pytest.raises(HTTPException) as error:
        attach_phytochemical_record(session.id, blocked.id, db, owner)
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as error:
        attach_phytochemical_record(session.id, record.id, db, other)
    assert error.value.status_code == 404


def test_vaccine_analysis_attachment_is_owner_scoped_bounded_and_excludes_sequence_and_paths(research_db):
    db, owner, other = research_db
    session = create_session(ResearchSessionCreate(), db, owner)
    sequence = "ACDEFGHIKLMNPQRSTVWY"
    project = VaccineProject(
        user_id=owner.id, name="Test vaccine project", source_accession="NP_123456",
        sequence=sequence, status="analyzed", config_json={"candidate_limit": 20},
        report_path="C:/private/vaccine/report.md", result_json={
            "sequenceProfile": {"length": len(sequence), "gravy": 0.1, "warnings": ["Review construct."], "methodNote": "Deterministic descriptor."},
            "analysisProvenance": {
                "analyzedAtUtc": "2026-11-23T00:00:00Z",
                "inputSequenceSha256": hashlib.sha256(sequence.encode("ascii")).hexdigest(),
                "predictors": {"mhcI": {"provider": "IEDB", "method": "test", "alleles": ["HLA-A*02:01"]}},
                "candidateRanking": {"limitations": "Not a calibrated probability."},
            },
            "candidates": [{"type": "mhc-i", "allele": "HLA-A*02:01", "start": 1, "end": 9,
                            "sequence": "ACDEFGHIK", "core": "CDEFGHI", "rankPercent": 0.2,
                            "compositeScore": 99.8, "requiresSafetyReview": True}],
            "files": {"report": "C:/private/vaccine/report.md"},
        },
    )
    db.add(project)
    db.commit()

    evidence = attach_vaccine_analysis(session.id, project.id, db, owner)
    summary = json.loads(evidence.snippet)
    assert evidence.source_identifier == f"vaccine:{project.id}"
    assert summary["sequence_length"] == len(sequence)
    assert summary["sequence_sha256"] == hashlib.sha256(sequence.encode("ascii")).hexdigest()
    assert summary["top_candidates_without_peptide_sequences"][0]["compositeScore"] == 99.8
    assert "sequence" not in summary["top_candidates_without_peptide_sequences"][0]
    assert "report_path" not in evidence.snippet and "C:/private" not in evidence.snippet
    assert sequence not in evidence.snippet and "ACDEFGHIK" not in evidence.snippet
    assert "protective immunity" in summary["scientific_limits"]
    assert attach_vaccine_analysis(session.id, project.id, db, owner).id == evidence.id

    with pytest.raises(HTTPException) as error:
        attach_vaccine_analysis(session.id, project.id, db, other)
    assert error.value.status_code == 404


def test_vaccine_analysis_attachment_rejects_unanalyzed_or_stale_sequence_results(research_db):
    db, owner, _ = research_db
    session = create_session(ResearchSessionCreate(), db, owner)
    project = VaccineProject(
        user_id=owner.id, name="Draft", sequence="ACDEFGHIK", status="profiled",
        config_json={}, result_json={},
    )
    db.add(project)
    db.commit()
    with pytest.raises(HTTPException) as error:
        attach_vaccine_analysis(session.id, project.id, db, owner)
    assert error.value.status_code == 409

    project.status = "analyzed"
    project.result_json = {"analysisProvenance": {"inputSequenceSha256": "0" * 64}}
    db.commit()
    with pytest.raises(HTTPException) as error:
        attach_vaccine_analysis(session.id, project.id, db, owner)
    assert error.value.status_code == 409


def test_markdown_export_escapes_html_and_embedded_markdown(research_db):
    db, owner, _ = research_db
    row = create_session(ResearchSessionCreate(title="Report"), db, owner)
    db.add(ResearchMessage(
        session_id=row.id, user_id=owner.id, role="assistant",
        content='![tracking](https://example.invalid/x) <script>alert(1)</script>',
    ))
    db.commit()
    exported = export_session(row.id, db, owner).body.decode("utf-8")
    assert "![tracking]" not in exported
    assert "<script>" not in exported
    assert "&lt;script&gt;" in exported


def test_hypotheses_enforce_session_evidence_ownership_and_human_review(research_db):
    db, owner, other = research_db
    session = create_session(ResearchSessionCreate(), db, owner)
    evidence = ResearchEvidence(
        session_id=session.id, user_id=owner.id, source="PubMed", source_identifier="123",
        title="Paper", url="https://pubmed.ncbi.nlm.nih.gov/123/", snippet="In vitro report.",
    )
    db.add(evidence)
    db.commit()
    hypothesis = create_research_hypothesis(
        session.id,
        ResearchHypothesisCreate(
            title="Follow-up question", statement="Compound X may affect target Y under condition Z.",
            rationale="An attached in vitro report motivates testing.", evidence_ids=[evidence.id],
        ),
        db, owner,
    )
    assert hypothesis.review_status == "unreviewed"
    assert hypothesis.evidence_ids == [evidence.id]
    reviewed = review_research_hypothesis(
        session.id, hypothesis.id, ResearchHypothesisDecision(review_status="accepted_for_followup"), db, owner,
    )
    assert reviewed.review_status == "accepted_for_followup"
    assert list_research_hypotheses(session.id, db, owner)[0].id == hypothesis.id
    with pytest.raises(HTTPException) as error:
        review_research_hypothesis(
            session.id, hypothesis.id, ResearchHypothesisDecision(review_status="declined"), db, other,
        )
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as error:
        create_research_hypothesis(
            session.id,
            ResearchHypothesisCreate(title="Bad link", statement="A claim", evidence_ids=[str(uuid.uuid4())]),
            db, owner,
        )
    assert error.value.status_code == 422


def test_experiment_plans_require_owned_assistant_context_and_human_approval(research_db):
    db, owner, other = research_db
    session = create_session(ResearchSessionCreate(title="Plan project"), db, owner)
    evidence = ResearchEvidence(
        session_id=session.id, user_id=owner.id, source="PubMed", source_identifier="123456",
        title="Assay report", url="https://pubmed.ncbi.nlm.nih.gov/123456/", snippet="In vitro evidence.",
    )
    unlinked_evidence = ResearchEvidence(
        session_id=session.id, user_id=owner.id, source="PubMed", source_identifier="222222",
        title="Unattached assay", url="https://pubmed.ncbi.nlm.nih.gov/222222/", snippet="Not included in the answer.",
    )
    other_session = create_session(ResearchSessionCreate(title="Other project"), db, other)
    foreign_evidence = ResearchEvidence(
        session_id=other_session.id, user_id=other.id, source="PubMed", source_identifier="654321",
        title="Other assay", url="https://pubmed.ncbi.nlm.nih.gov/654321/", snippet="Other evidence.",
    )
    message = ResearchMessage(
        session_id=session.id, user_id=owner.id, role="assistant", content="Consider a target-engagement assay.",
        provider="test-provider", evidence_ids=[],
    )
    db.add_all([evidence, unlinked_evidence, foreign_evidence, message])
    db.commit()
    message.evidence_ids = [evidence.id]
    db.commit()
    payload = ResearchExperimentPlanCreate(
        title="Target engagement follow-up", objective="Evaluate whether the computational hypothesis warrants assay testing.",
        steps=["Review target and assay selection", "Define positive and negative controls"],
        evidence_ids=[evidence.id], source_message_id=message.id,
    )
    plan = create_experiment_plan(session.id, payload, db, owner)
    assert plan.status == "proposed" and plan.source_message_id == message.id
    assert plan.evidence_ids == [evidence.id] and plan.steps_json == payload.steps
    assert list_experiment_plans(session.id, db, owner)[0].id == plan.id

    with pytest.raises(HTTPException) as error:
        review_experiment_plan(session.id, plan.id, ResearchExperimentPlanDecision(status="completed"), db, owner)
    assert error.value.status_code == 409
    approved = review_experiment_plan(
        session.id, plan.id, ResearchExperimentPlanDecision(status="approved"), db, owner,
    )
    assert approved.status == "approved" and approved.reviewed_by_user_id == owner.id and approved.reviewed_at
    completed = review_experiment_plan(
        session.id, plan.id, ResearchExperimentPlanDecision(status="completed"), db, owner,
    )
    assert completed.status == "completed"
    with pytest.raises(HTTPException) as error:
        review_experiment_plan(session.id, plan.id, ResearchExperimentPlanDecision(status="declined"), db, owner)
    assert error.value.status_code == 409
    with pytest.raises(HTTPException) as error:
        review_experiment_plan(session.id, plan.id, ResearchExperimentPlanDecision(status="declined"), db, other)
    assert error.value.status_code == 404

    with pytest.raises(HTTPException) as error:
        create_experiment_plan(
            session.id, ResearchExperimentPlanCreate(
                title="Foreign evidence", objective="A bounded goal.", steps=["Check controls"], evidence_ids=[foreign_evidence.id],
            ), db, owner,
        )
    assert error.value.status_code == 422
    with pytest.raises(HTTPException) as error:
        create_experiment_plan(
            session.id, ResearchExperimentPlanCreate(
                title="Unlinked evidence", objective="A bounded goal.", steps=["Check controls"],
                evidence_ids=[unlinked_evidence.id], source_message_id=message.id,
            ), db, owner,
        )
    assert error.value.status_code == 422


def test_experiment_plan_schema_bounds_and_rejects_empty_or_duplicate_steps():
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="at least 1 item"):
        ResearchExperimentPlanCreate(title="Plan", objective="Goal", steps=[])
    with pytest.raises(ValidationError, match="non-space"):
        ResearchExperimentPlanCreate(title="Plan", objective="Goal", steps=["  "])
    with pytest.raises(ValidationError, match="unique"):
        ResearchExperimentPlanCreate(title="Plan", objective="Goal", steps=["Review assay", "review assay"])
    with pytest.raises(ValidationError, match="Source message identifier"):
        ResearchExperimentPlanCreate(title="Plan", objective="Goal", steps=["Review"], source_message_id="not-an-id")


def test_reports_create_snapshots_immutable_revisions_and_approval(research_db):
    db, owner, _ = research_db
    session = create_session(ResearchSessionCreate(title="Target project"), db, owner)
    evidence = ResearchEvidence(
        session_id=session.id, user_id=owner.id, source="Crossref", source_identifier="10.1234/paper",
        title="Paper", url="https://doi.org/10.1234/paper", snippet="Evidence snippet.",
    )
    message = ResearchMessage(
        session_id=session.id, user_id=owner.id, role="assistant", content="AI hypothesis needs validation.",
        provider="offline", evidence_ids=[],
    )
    hypothesis = ResearchHypothesis(
        session_id=session.id, user_id=owner.id, title="Follow-up hypothesis",
        statement="Test target engagement in a biochemical assay.", rationale="Computational result only.",
        evidence_ids=[], review_status="unreviewed",
    )
    db.add_all([evidence, message, hypothesis])
    db.flush()
    plan = ResearchExperimentPlan(
        session_id=session.id, user_id=owner.id, source_message_id=message.id,
        title="Follow-up assay", objective="Check whether target engagement can be confirmed.",
        steps_json=["Select orthogonal assay", "Predefine controls"], evidence_ids=[evidence.id], status="proposed",
    )
    db.add(plan)
    db.commit()
    first = create_research_report(session.id, ResearchReportCreate(title="Project summary"), db, owner)
    assert first.revision == 1 and first.status == "draft"
    assert "deterministic snapshot" in first.content_markdown
    assert "Test target engagement" in first.content_markdown
    assert "Human-reviewed experiment plans" in first.content_markdown
    assert r"Follow\-up assay" in first.content_markdown
    assert "Select orthogonal assay" in first.content_markdown
    assert r"10\.1234/paper" in first.content_markdown
    second = create_research_report_revision(
        session.id, first.report_key,
        ResearchReportRevisionCreate(title="Project summary", content_markdown="# Revised\n\nHuman edited draft."),
        db, owner,
    )
    assert second.revision == 2 and second.status == "draft"
    assert first.content_markdown != second.content_markdown
    approved = set_research_report_approval(
        session.id, first.report_key, 2, ResearchReportApproval(approved=True), db, owner,
    )
    assert approved.status == "approved" and approved.approved_by_user_id == owner.id
    latest = create_research_report_revision(
        session.id, first.report_key,
        ResearchReportRevisionCreate(title="Project summary", content_markdown="# New draft"),
        db, owner,
    )
    assert latest.revision == 3 and latest.status == "draft"
    assert db.get(ResearchReport, second.id).status == "approved"
    history = list_research_reports(session.id, db, owner)
    assert [row.revision for row in history] == [3, 2, 1]
    export = export_research_report(session.id, first.report_key, 3, db, owner)
    assert export.body.decode() == "# New draft"
    assert export.headers["X-Research-Report-Revision"] == "3"


def test_research_docx_export_is_valid_bounded_and_xml_escaped():
    data = build_research_report_docx(
        title='Report <script>alert("x")</script>',
        markdown="# Evidence\n\n- PMID: 123\n1. Human review\n\nInjected <script> & text\x01",
        revision=4, status="approved",
    )
    with ZipFile(BytesIO(data)) as archive:
        assert archive.testzip() is None
        assert {"[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/styles.xml"}.issubset(archive.namelist())
        document = archive.read("word/document.xml")
        root = ET.fromstring(document)
    word_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    text = " ".join(node.text or "" for node in root.iter(f"{word_ns}t"))
    assert "revision 4 | approved" in text
    assert "PMID: 123" in text and "1. Human review" in text
    assert "<script>" in text and "alert" in text
    assert "\x01" not in text
    with pytest.raises(ValueError, match="too large"):
        build_research_report_docx(title="x", markdown="x" * 30001, revision=1, status="draft")


def test_research_report_schema_rejects_active_content():
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="Raw HTML"):
        ResearchReportCreate(title="Unsafe", content_markdown="<script>alert(1)</script>")
    with pytest.raises(ValidationError, match="Active-content"):
        ResearchReportRevisionCreate(title="Unsafe", content_markdown="[click](javascript:alert(1))")
    with pytest.raises(ValidationError, match="Remote images"):
        ResearchReportCreate(title="Unsafe", content_markdown="![tracking](https://example.invalid/i.png)")


def test_research_workspace_api_persists_hypothesis_reports_and_enforces_owner(research_api):
    client, sessions = research_api
    with sessions() as db:
        owner = User(email="phase18-owner@example.org", password_hash="test")
        other = User(email="phase18-other@example.org", password_hash="test")
        db.add_all([owner, other])
        db.commit()
        owner_id, other_id = owner.id, other.id
    owner_headers = {"Authorization": f"Bearer {create_access_token(str(owner_id))}"}
    other_headers = {"Authorization": f"Bearer {create_access_token(str(other_id))}"}
    session = client.post("/research/sessions", json_body={"title": "Phase 18"}, headers=owner_headers)
    session_id = session.json()["id"]
    hypothesis = client.post(
        f"/research/sessions/{session_id}/hypotheses",
        json_body={"title": "Hypothesis", "statement": "Test target Z."}, headers=owner_headers,
    )
    assert hypothesis.status_code == 201
    hypothesis_id = hypothesis.json()["id"]
    report = client.post(
        f"/research/sessions/{session_id}/reports",
        json_body={"title": "Research report"}, headers=owner_headers,
    )
    assert report.status_code == 201 and report.json()["revision"] == 1
    report_key = report.json()["report_key"]
    revision = client.request(
        "PUT", f"/research/sessions/{session_id}/reports/{report_key}",
        json_body={"title": "Research report", "content_markdown": "Edited review draft."}, headers=owner_headers,
    )
    assert revision.status_code == 201 and revision.json()["revision"] == 2
    approve = client.request(
        "PATCH", f"/research/sessions/{session_id}/reports/{report_key}/revisions/2/approval",
        json_body={"approved": True}, headers=owner_headers,
    )
    assert approve.status_code == 200 and approve.json()["status"] == "approved"
    previous_export = client.get(
        f"/research/sessions/{session_id}/reports/{report_key}/revisions/1/export", headers=owner_headers,
    )
    assert previous_export.status_code == 200
    assert "deterministic snapshot" in previous_export._body.decode()
    docx_export = client.get(
        f"/research/sessions/{session_id}/reports/{report_key}/revisions/2/export.docx", headers=owner_headers,
    )
    assert docx_export.status_code == 200
    assert docx_export.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    assert docx_export._body.startswith(b"PK")
    assert client.get(
        f"/research/sessions/{session_id}/reports/{report_key}/revisions/2/export.docx", headers=other_headers,
    ).status_code == 404
    assert client.get(f"/research/sessions/{session_id}/reports", headers=other_headers).status_code == 404
    plan = client.post(
        f"/research/sessions/{session_id}/experiment-plans",
        json_body={"title": "Follow-up", "objective": "Review an assay proposal.", "steps": ["Choose controls"]},
        headers=owner_headers,
    )
    assert plan.status_code == 201 and plan.json()["status"] == "proposed"
    plan_id = plan.json()["id"]
    assert client.get(f"/research/sessions/{session_id}/experiment-plans", headers=other_headers).status_code == 404
    assert client.request(
        "PATCH", f"/research/sessions/{session_id}/experiment-plans/{plan_id}",
        json_body={"status": "approved"}, headers=other_headers,
    ).status_code == 404
    assert client.request(
        "PATCH", f"/research/sessions/{session_id}/hypotheses/{hypothesis_id}",
        json_body={"review_status": "accepted_for_followup"}, headers=other_headers,
    ).status_code == 404
    deleted = client.request("DELETE", f"/research/sessions/{session_id}", headers=owner_headers)
    assert deleted.status_code == 204
    with sessions() as db:
        assert db.query(ResearchHypothesis).filter_by(session_id=session_id).count() == 0
        assert db.query(ResearchExperimentPlan).filter_by(session_id=session_id).count() == 0
        assert db.query(ResearchReport).filter_by(session_id=session_id).count() == 0


@pytest.mark.skipif(not _has_isolated_stage2_postgres(), reason="isolated Stage II PostgreSQL test URL not configured")
def test_postgres_ai_monthly_quota_reservation_is_atomic():
    url = make_url(os.environ["MOLIDOCK_TEST_POSTGRES_URL"])
    if url.host not in {"127.0.0.1", "localhost", "::1"} or url.database != "molidock_stage2_test":
        pytest.fail("AI quota concurrency test requires isolated loopback DB molidock_stage2_test")
    engine = create_engine(url)
    sessions = sessionmaker(bind=engine)
    email = f"ai-quota-race-{uuid.uuid4()}@example.org"
    with sessions() as db:
        user = User(email=email, password_hash="test")
        db.add(user)
        db.commit()
        user_id = user.id
    settings = SimpleNamespace(
        ai_max_monthly_requests_free=1, ai_max_monthly_requests_pro=1, ai_max_monthly_requests_lab=1,
    )
    barrier = threading.Barrier(2)

    def reserve():
        with sessions() as db:
            user = db.get(User, user_id)
            barrier.wait(timeout=10)
            try:
                _reserve_monthly_request(db, user, settings)
                return "reserved"
            except HTTPException as error:
                return error.status_code

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = sorted(pool.map(lambda _index: reserve(), range(2)), key=str)
        assert outcomes == [429, "reserved"]
    finally:
        with sessions() as db:
            db.query(ResearchUsageQuota).filter_by(user_id=user_id).delete()
            db.delete(db.get(User, user_id))
            db.commit()
        engine.dispose()


@pytest.mark.skipif(not _has_isolated_stage2_postgres(), reason="isolated Stage II PostgreSQL test URL not configured")
def test_postgres_report_revisions_serialize_concurrent_edits():
    url = make_url(os.environ["MOLIDOCK_TEST_POSTGRES_URL"])
    if url.host not in {"127.0.0.1", "localhost", "::1"} or url.database != "molidock_stage2_test":
        pytest.fail("Report revision concurrency test requires loopback DB molidock_stage2_test")
    engine = create_engine(url)
    sessions = sessionmaker(bind=engine)
    with sessions() as db:
        owner = User(email=f"report-race-{uuid.uuid4()}@example.org", password_hash="test")
        db.add(owner)
        db.flush()
        session = ResearchSession(user_id=owner.id, title="Concurrent report")
        db.add(session)
        db.flush()
        report = ResearchReport(
            session_id=session.id, user_id=owner.id, report_key=str(uuid.uuid4()),
            revision=1, title="Concurrent report", content_markdown="Initial.", status="draft",
        )
        db.add(report)
        db.commit()
        user_id, session_id, report_key = owner.id, session.id, report.report_key

    def revise(index):
        with sessions() as db:
            owner = db.get(User, user_id)
            return create_research_report_revision(
                session_id, report_key,
                ResearchReportRevisionCreate(title="Concurrent report", content_markdown=f"Concurrent edit {index}."),
                db, owner,
            ).revision

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            revisions = sorted(pool.map(revise, (1, 2)))
        assert revisions == [2, 3]
        with sessions() as db:
            latest = list_research_reports(session_id, db, db.get(User, user_id))[0]
            assert latest.revision == 3
    finally:
        with sessions() as db:
            db.query(ResearchReport).filter_by(session_id=session_id).delete(synchronize_session=False)
            db.delete(db.get(ResearchSession, session_id))
            db.delete(db.get(User, user_id))
            db.commit()
        engine.dispose()


def test_external_provider_requires_consent_and_rejects_fabricated_citation(monkeypatch):
    settings = SimpleNamespace(
        ai_provider="openai_compatible", ai_base_url="https://provider.example/v1", ai_api_key="server-only",
        ai_model="test-model", ai_timeout_seconds=2,
    )
    with pytest.raises(research_assistant.ResearchProviderUnavailable, match="consent"):
        research_assistant.generate_answer("question", [], [], settings, external_consent=False)

    class Response:
        headers = {}

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size):
            body = {"choices": [{"message": {"content": json.dumps({"answer": "Grounded answer", "evidence_ids": ["invented"]})}}]}
            yield json.dumps(body).encode()

        def close(self):
            pass

    monkeypatch.setattr(research_assistant.requests, "post", lambda *_a, **_k: Response())
    evidence = [{"id": "real-id", "title": "Source", "source_identifier": "PMID:1", "snippet": ""}]
    with pytest.raises(research_assistant.ResearchProviderError, match="citation"):
        research_assistant.generate_answer("question", evidence, [], settings, external_consent=True, consent_provider=research_assistant.consent_scope(settings))


def test_external_provider_returns_validated_answer_and_usage(monkeypatch):
    settings = SimpleNamespace(
        ai_provider="openai_compatible", ai_base_url="https://provider.example/v1", ai_api_key="server-only",
        ai_model="test-model", ai_timeout_seconds=2,
    )
    evidence = [{"id": "evidence-1", "title": "Source", "source_identifier": "PMID:1", "snippet": "Observed in vitro."}]

    class Response:
        headers = {"Content-Length": "160"}

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size):
            body = {"choices": [{"message": {"content": json.dumps({"answer": "This source reports an in vitro observation.", "evidence_ids": ["evidence-1"]})}}], "usage": {"prompt_tokens": 51, "completion_tokens": 14}}
            yield json.dumps(body).encode()

        def close(self):
            pass

    observed = {}
    def fake_post(url, **kwargs):
        observed.update(url=url, kwargs=kwargs)
        return Response()

    monkeypatch.setattr(research_assistant.requests, "post", fake_post)
    result = research_assistant.generate_answer(
        "Summarize", evidence, [], settings, external_consent=True,
        consent_provider=research_assistant.consent_scope(settings),
    )
    assert result["evidence_ids"] == ["evidence-1"]
    assert result["input_tokens"] == 51
    assert result["output_tokens"] == 14
    assert observed["url"] == "https://provider.example/v1/chat/completions"
    assert "server-only" not in json.dumps(observed["kwargs"]["json"])
    assert "tools" not in observed["kwargs"]["json"]


def test_assistant_receives_allowlisted_evidence_provenance(research_db, monkeypatch):
    db, owner, _ = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    evidence = ResearchEvidence(
        session_id=row.id, user_id=owner.id, source="MoliDock Pro",
        source_identifier="job-123", title="Docking result: target and compound",
        url="", year=2026, snippet="Score and pose are computational outputs.", metadata_json={},
    )
    db.add(evidence)
    db.commit()
    settings = SimpleNamespace(
        ai_provider="offline", ai_base_url="", ai_model="",
        ai_max_monthly_requests_free=5, ai_max_monthly_requests_pro=10, ai_max_monthly_requests_lab=20,
    )
    observed = {}
    monkeypatch.setattr("app.routers.research.get_settings", lambda: settings)

    def fake_generate(question, records, history, _settings, **_kwargs):
        observed["records"] = records
        return {
            "answer": "Offline mode is active.", "evidence_ids": [], "provider": "offline", "model": "",
            "input_tokens": None, "output_tokens": None,
        }

    monkeypatch.setattr("app.routers.research.generate_answer", fake_generate)
    ask_research_assistant(row.id, ResearchMessageCreate(question="Explain this result."), db, owner)

    assert observed["records"] == [{
        "id": evidence.id, "source": "MoliDock Pro", "source_identifier": "job-123",
        "year": 2026, "title": "Docking result: target and compound",
        "snippet": "Score and pose are computational outputs.",
    }]


def test_provider_consent_is_bound_to_configured_provider(monkeypatch):
    settings = SimpleNamespace(
        ai_provider="openai_compatible", ai_base_url="https://provider.example/v1", ai_api_key="server-only",
        ai_model="test-model", ai_timeout_seconds=2,
    )
    with pytest.raises(research_assistant.ResearchProviderUnavailable, match="currently configured"):
        research_assistant.generate_answer(
            "question", [], [], settings, external_consent=True, consent_provider="PubMed+offline+wrongfingerprint",
        )


def test_pubmed_adapter_deduplicates_and_returns_traceable_abstract(monkeypatch):
    class Response:
        headers = {}
        encoding = "utf-8"

        def __init__(self, body):
            self.body = body.encode()

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size):
            yield self.body

        def close(self):
            pass

    bodies = [
        {"esearchresult": {"idlist": ["123"]}},
        '<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID><Article><Abstract><AbstractText Label="RESULTS">Observed in vitro.</AbstractText></Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>',
        {"result": {"uids": ["123"], "123": {"title": "Example paper", "pubdate": "2024 Jan"}}},
    ]

    class Client:
        def __init__(self):
            self.index = 0

        def get(self, *_a, **_k):
            item = bodies[self.index]
            self.index += 1
            return Response(item if isinstance(item, str) else json.dumps(item))

    monkeypatch.setattr("app.services.literature.get_settings", lambda: SimpleNamespace(ncbi_base_url="https://eutils.ncbi.nlm.nih.gov/entrez/eutils", ncbi_timeout_seconds=5, ncbi_tool="test", ncbi_email="", ncbi_api_key=""))
    rows = search_pubmed("target name", http_client=Client())
    assert len(rows) == 1
    assert rows[0]["source_identifier"] == "123"
    assert rows[0]["year"] == 2024
    assert "Observed in vitro" in rows[0]["snippet"]
    assert rows[0]["metadata"]["full_text_ingested"] is False


def test_external_consent_can_be_revoked(research_db, monkeypatch):
    db, owner, _ = research_db
    row = create_session(ResearchSessionCreate(), db, owner)
    monkeypatch.setattr("app.routers.research.get_settings", lambda: SimpleNamespace(
        ai_provider="openai_compatible", ai_base_url="https://provider.example/v1", ai_api_key="test",
        ai_model="test", ai_timeout_seconds=2,
    ))
    granted = update_external_consent(row.id, ResearchConsentUpdate(allow_external_data=True), db, owner)
    assert granted.external_data_consent is True
    revoked = update_external_consent(row.id, ResearchConsentUpdate(allow_external_data=False), db, owner)
    assert revoked.external_data_consent is False
    assert db.execute(select(ResearchEvidence).where(ResearchEvidence.session_id == row.id)).scalars().all() == []
