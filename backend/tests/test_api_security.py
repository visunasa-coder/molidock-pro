from collections.abc import Generator
import asyncio
from io import BytesIO
import json
import hmac
import hashlib
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode, urlsplit

import pytest
from requests import Timeout
from fastapi import BackgroundTasks, HTTPException, UploadFile
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import CompoundRecord, DockingJob, JobStatus, StripeWebhookEvent, User, VaccineProject
from app import security as security_module
from app.security import create_access_token, decode_access_token, hash_password, verify_password
from app.routers import docking as docking_router
from app.services import docking as docking_service
from app.services import files as files_service, subscriptions as subscriptions_service
from app.services.docking import DockingCancelledError, DockingPipeline, claim_queued_job, derive_vina_seed
from app.services import ncbi as ncbi_service
from app.routers import auto as auto_router


class ASGIResponse:
    def __init__(self, status_code: int, body: bytes, headers: dict[str, str]) -> None:
        self.status_code = status_code
        self._body = body
        self.headers = headers

    def json(self) -> dict | list:
        return json.loads(self._body)


class ASGIClient:
    """Small in-process ASGI harness that avoids an extra HTTP test dependency."""

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def get(self, path: str, *, headers: dict[str, str] | None = None) -> ASGIResponse:
        return self.request("GET", path, headers=headers)

    def post(
        self,
        path: str,
        *,
        json_body: dict | None = None,
        data: dict[str, str] | None = None,
        raw_body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> ASGIResponse:
        return self.request("POST", path, json_body=json_body, data=data, raw_body=raw_body, headers=headers)

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict | None = None,
        data: dict[str, str] | None = None,
        raw_body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> ASGIResponse:
        parts = urlsplit(path)
        body = b""
        request_headers = {"accept": "application/json", **(headers or {})}
        if raw_body is not None:
            body = raw_body
            request_headers.setdefault("content-type", "application/json")
        elif json_body is not None:
            body = json.dumps(json_body).encode()
            request_headers.setdefault("content-type", "application/json")
        elif data is not None:
            body = urlencode(data).encode()
            request_headers.setdefault("content-type", "application/x-www-form-urlencoded")

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": parts.path,
            "raw_path": parts.path.encode(),
            "query_string": parts.query.encode(),
            "root_path": "",
            "headers": [(key.lower().encode(), value.encode()) for key, value in request_headers.items()],
            "client": ("testclient", 50000),
            "server": ("testserver", 80),
            "state": {},
        }
        response_messages = []
        has_received_body = False

        async def receive():
            nonlocal has_received_body
            if has_received_body:
                return {"type": "http.disconnect"}
            has_received_body = True
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            response_messages.append(message)

        asyncio.run(app(scope, receive, send))
        response_start = next(message for message in response_messages if message["type"] == "http.response.start")
        status_code = response_start["status"]
        response_headers = {key.decode().lower(): value.decode() for key, value in response_start.get("headers", [])}
        response_body = b"".join(
            message.get("body", b"")
            for message in response_messages
            if message["type"] == "http.response.body"
        )
        return ASGIResponse(status_code, response_body, response_headers)


@pytest.fixture
def api_client() -> Generator[tuple[ASGIClient, sessionmaker[Session]], None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    testing_sessions = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db() -> Generator[Session, None, None]:
        session = testing_sessions()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with ASGIClient() as client:
            yield client, testing_sessions
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def make_user(db: Session, email: str) -> User:
    user = User(email=email, password_hash=hash_password("a-long-test-password"))
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_registration_login_and_me_endpoint(api_client) -> None:
    client, _ = api_client
    registered = client.post(
        "/auth/register",
        json_body={"email": "Researcher@Example.org", "password": "a-long-test-password", "full_name": "Researcher"},
    )
    assert registered.status_code == 201
    assert registered.json()["email"] == "researcher@example.org"

    denied = client.post(
        "/auth/token",
        data={"username": "researcher@example.org", "password": "wrong-password"},
    )
    assert denied.status_code == 401

    logged_in = client.post(
        "/auth/token",
        data={"username": "researcher@example.org", "password": "a-long-test-password"},
    )
    assert logged_in.status_code == 200
    token = logged_in.json()["access_token"]
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == "researcher@example.org"


def test_screening_campaign_api_requires_review_approval_and_scopes_ownership(api_client) -> None:
    client, sessions = api_client
    with sessions() as db:
        owner = make_user(db, "campaign-owner@example.org")
        other = make_user(db, "campaign-other@example.org")
        source = DockingJob(
            user_id=owner.id, protein_name="Reviewed target", ligand_name="reference",
            status=JobStatus.completed,
            input_json={"protein_path": "C:/managed/receptor.pdbqt", "protein_sha256": "a" * 64,
                        "box": {"center_x": 0, "center_y": 0, "center_z": 0, "size_x": 20, "size_y": 20,
                                "size_z": 20, "exhaustiveness": 8, "num_modes": 5}},
            result_json={}, work_dir="C:/managed/source-job",
        )
        compounds = [CompoundRecord(user_id=owner.id, name=f"Distinct {i}", input_smiles=smi, canonical_smiles=smi,
                                    source="test", source_identifier=str(i), descriptor_json={})
                     for i, smi in enumerate(("CCO", "CCN"), start=1)]
        db.add(source)
        db.add_all(compounds)
        db.commit()
        db.refresh(source)
        compound_ids = [compound.id for compound in compounds]
        owner_id, other_id, source_id = owner.id, other.id, source.id

    owner_headers = {"Authorization": f"Bearer {create_access_token(str(owner_id))}"}
    other_headers = {"Authorization": f"Bearer {create_access_token(str(other_id))}"}
    payload = {
        "title": "Reviewed two-compound campaign", "source_job_id": source_id,
        "compound_ids": compound_ids, "target_id": "GENE1",
        "mechanism_review": "Evidence review documents target mechanism and source identifiers.",
        "therapeutic_direction": "Activation is hypothesized; review direction before interpretation.",
        "druggability_review": "Structure and literature review recorded; association score is not target suitability.",
        "structure_review": "Completed owned receptor run provides the coordinate source for this reviewed campaign.",
        "seconds_per_pair_estimate": 60, "max_wall_seconds": 600, "max_cpu_hours": 2,
        "max_concurrent_jobs": 1,
    }
    created = client.post("/screening/campaigns", json_body=payload, headers=owner_headers)
    assert created.status_code == 201, created.json()
    campaign_id = created.json()["id"]
    assert created.json()["status"] == "awaiting_approval"
    assert created.json()["resource_estimate_json"]["pair_count"] == 2
    assert client.get(f"/screening/campaigns/{campaign_id}", headers=other_headers).status_code == 404
    with sessions() as db:
        assert db.query(DockingJob).filter(DockingJob.user_id == owner_id).count() == 1

    approved = client.post(f"/screening/campaigns/{campaign_id}/approval", json_body={"approved": True, "acknowledge_computational_evidence": False}, headers=owner_headers)
    assert approved.status_code == 422
    approved = client.post(f"/screening/campaigns/{campaign_id}/approval", json_body={"approved": True, "acknowledge_computational_evidence": True}, headers=owner_headers)
    assert approved.status_code == 200 and approved.json()["status"] == "queued"
    paused = client.post(f"/screening/campaigns/{campaign_id}/pause", headers=owner_headers)
    assert paused.status_code == 200 and paused.json()["status"] == "paused"
    resumed = client.post(f"/screening/campaigns/{campaign_id}/resume", headers=owner_headers)
    assert resumed.status_code == 200 and resumed.json()["status"] == "queued"


def test_access_token_decoder_accepts_existing_hs256_token(monkeypatch) -> None:
    # Fixed test-only legacy JWT verifies wire-format compatibility across JWT libraries.
    monkeypatch.setattr(
        security_module,
        "get_settings",
        lambda: SimpleNamespace(secret_key="molidock-compat-secret-2026-long"),
    )
    legacy_token = (
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
        "eyJzdWIiOiJsZWdhY3ktdGVzdC11c2VyIiwiZXhwIjo0MTAyNDQ0ODAwfQ."
        "P5he5cvCGAV1duaE2Vej4KQqHEsYA7lPl35Yv6wk2E8"
    )

    assert decode_access_token(legacy_token) == "legacy-test-user"


def test_registration_commit_time_unique_conflict_returns_generic_409(api_client, monkeypatch) -> None:
    client, _ = api_client

    def raise_unique_conflict(_self):
        raise IntegrityError("INSERT INTO users", {}, RuntimeError("database detail"))

    monkeypatch.setattr(Session, "commit", raise_unique_conflict)
    response = client.post(
        "/auth/register",
        json_body={
            "email": "race@example.org",
            "password": "a-long-test-password",
            "full_name": "Researcher",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Email is already registered"


def test_inactive_account_cannot_obtain_authentication_token(api_client) -> None:
    client, sessions = api_client
    with sessions() as db:
        user = make_user(db, "inactive@example.org")
        user.is_active = False
        db.commit()

    response = client.post(
        "/auth/token",
        data={"username": "inactive@example.org", "password": "a-long-test-password"},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid email or password"


def test_researcher_cannot_access_private_engine_or_benchmark_laboratory(api_client, monkeypatch) -> None:
    from app import deps as deps_module

    client, sessions = api_client
    monkeypatch.setattr(deps_module, "get_settings", lambda: SimpleNamespace(platform_admin_user_ids=""))
    with sessions() as db:
        user = make_user(db, "private-lab-researcher@example.org")
        token = create_access_token(str(user.id))

    headers = {"Authorization": f"Bearer {token}"}
    from app.routers import health as health_router
    monkeypatch.setattr(health_router, "get_settings", lambda: SimpleNamespace(prepare_receptor_binary="", storage_dir=Path.cwd()))
    monkeypatch.setattr(health_router, "engine", SimpleNamespace(connect=lambda: (_ for _ in ()).throw(RuntimeError("isolated unavailable fixture"))))
    monkeypatch.setattr(health_router, "get_engine_registry", lambda _settings: {
        "engines": [{"id": "autodock_vina", "version_verified": True, "execution_verified": False, "status": "version_verified"}],
        "preparation_tools": [],
    })
    assert client.get("/health").json() == {"status": "ok"}
    public_ready = client.get("/ready")
    assert "checks" not in public_ready.json()
    assert client.get("/internal/readiness", headers=headers).status_code == 403
    profile = client.get("/auth/me", headers=headers)
    assert profile.status_code == 200
    assert profile.json()["platform_admin"] is False
    capabilities = client.get("/health/capabilities", headers=headers)
    assert capabilities.status_code == 200
    assert "environment" not in capabilities.json()
    assert "binaries" not in capabilities.json()
    assert client.get("/engines", headers=headers).status_code == 403
    assert client.get("/validation/benchmarks", headers=headers).status_code == 403
    assert client.post("/validation/benchmarks/inputs", headers=headers).status_code == 403

    from app.routers import engines as engines_router
    monkeypatch.setattr(deps_module, "get_settings", lambda: SimpleNamespace(platform_admin_user_ids=str(user.id)))
    monkeypatch.setattr(engines_router, "get_engine_registry", lambda _settings: {"engines": [], "preparation_tools": []})
    monkeypatch.setattr(engines_router, "probe_rdkit_capabilities", lambda: {})
    assert client.get("/auth/me", headers=headers).json()["platform_admin"] is True
    assert client.get("/engines", headers=headers).status_code == 200
    assert client.get("/validation/benchmarks", headers=headers).status_code == 200


def test_registration_cannot_assign_platform_administrator_access(api_client, monkeypatch) -> None:
    from app import deps as deps_module

    client, _ = api_client
    monkeypatch.setattr(deps_module, "get_settings", lambda: SimpleNamespace(platform_admin_user_ids=""))
    registered = client.post(
        "/auth/register",
        json_body={
            "email": "self-promote@example.org",
            "password": "a-long-test-password",
            "full_name": "Researcher",
            "platform_admin": True,
        },
    )
    assert registered.status_code == 201
    assert registered.json()["platform_admin"] is False


def test_platform_admin_allowlist_uses_positive_configured_database_ids() -> None:
    from app.deps import is_platform_admin
    from types import SimpleNamespace

    assert is_platform_admin(SimpleNamespace(id=23), SimpleNamespace(platform_admin_user_ids="12, 23"))
    assert not is_platform_admin(SimpleNamespace(id=23), SimpleNamespace(platform_admin_user_ids="broken,0,-23"))


def test_protected_routes_reject_missing_or_malformed_tokens(api_client) -> None:
    client, _ = api_client
    assert client.get("/auth/me").status_code == 401
    assert client.get("/admet/compound?name=aspirin").status_code == 401
    assert client.post("/chemistry/descriptors", json_body={"smiles": "CCO"}).status_code == 401
    assert client.post("/chemistry/omics/integrate", json_body={"layers": []}).status_code == 401
    assert client.post("/chemistry/sequence/fastq-file-quality", raw_body=b"--b--\r\n", headers={"content-type": "multipart/form-data; boundary=b"}).status_code == 401
    assert client.post("/chemistry/sequence/sanger-ab1", raw_body=b"--b--\r\n", headers={"content-type": "multipart/form-data; boundary=b"}).status_code == 401
    assert client.post("/chemistry/genomics/variants/validate-vcf", json_body={"vcf_text": "x", "reference_sequence": "A"}).status_code == 401
    assert client.post("/chemistry/systems-biology/enrichment", json_body={"selected_genes": ["G1"], "universe": ["G1", "G2", "G3"], "gene_sets": {"set": ["G1"]}}).status_code == 401
    assert client.post("/toxicity/predict", json_body={"smiles": "CCO"}).status_code == 401
    malformed_subject = create_access_token("not-an-integer")
    response = client.get("/auth/me", headers={"Authorization": f"Bearer {malformed_subject}"})
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid authentication token"


def test_biological_provider_routes_require_authentication(api_client) -> None:
    client, _ = api_client
    paths = [
        "/compound/search?name=aspirin",
        "/compound/download-sdf/702",
        "/compound/convert-pdbqt/702",
        "/compound/files/702/sdf",
        "/protein/search?name=kinase",
        "/protein/download/1ABC",
        "/protein/prepare/1ABC",
        "/protein/grid/1ABC",
        "/protein/files/1ABC/pdb",
    ]
    assert all(client.get(path).status_code == 401 for path in paths)


def test_vaccine_ncbi_provider_failure_does_not_expose_api_key(api_client, monkeypatch) -> None:
    client, sessions = api_client
    with sessions() as db:
        user = make_user(db, "provider-error@example.org")
        user_id = user.id
    monkeypatch.setattr(
        ncbi_service,
        "get_settings",
        lambda: SimpleNamespace(
            ncbi_base_url="https://eutils.ncbi.nlm.nih.gov/entrez/eutils",
            ncbi_timeout_seconds=5,
            ncbi_tool="MoliDockPro",
            ncbi_email="",
            ncbi_api_key="TOP_SECRET_TEST_KEY",
        ),
    )

    def fail_request(*_args, **_kwargs):
        raise Timeout("request failed for api_key=TOP_SECRET_TEST_KEY")

    monkeypatch.setattr(ncbi_service.requests, "get", fail_request)
    headers = {"Authorization": f"Bearer {create_access_token(str(user_id))}"}
    response = client.get("/vaccine/source/search?query=kinase", headers=headers)
    assert response.status_code == 502
    assert response.json()["detail"] == "NCBI protein search request failed."
    assert "TOP_SECRET_TEST_KEY" not in response.json()["detail"]


def test_cors_allows_configured_origin_and_rejects_arbitrary_vercel_origin(api_client) -> None:
    client, _ = api_client
    allowed = client.request(
        "OPTIONS",
        "/auth/me",
        headers={"Origin": "http://localhost:5180", "Access-Control-Request-Method": "GET"},
    )
    assert allowed.status_code == 200
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:5180"

    denied = client.request(
        "OPTIONS",
        "/auth/me",
        headers={"Origin": "https://untrusted-preview.vercel.app", "Access-Control-Request-Method": "GET"},
    )
    assert denied.status_code == 400
    assert "access-control-allow-origin" not in denied.headers


def test_protected_research_resources_are_owner_scoped(api_client) -> None:
    client, sessions = api_client
    with sessions() as db:
        owner = make_user(db, "owner@example.org")
        other = make_user(db, "other@example.org")
        job = DockingJob(
            user_id=owner.id,
            protein_name="Target",
            ligand_name="Ligand",
            work_dir="/tmp/test-job",
        )
        project = VaccineProject(
            user_id=owner.id,
            name="Test project",
            sequence="SLYNTVATL",
        )
        compound = CompoundRecord(
            user_id=owner.id,
            name="Ethanol",
            input_smiles="CCO",
            canonical_smiles="CCO",
            descriptor_json={"molecular_formula": "C2H6O"},
        )
        db.add_all([job, project, compound])
        db.commit()
        job_id, project_id, compound_id, owner_id, other_id = job.id, project.id, compound.id, owner.id, other.id

    owner_token = create_access_token(str(owner_id))
    other_token = create_access_token(str(other_id))
    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    other_headers = {"Authorization": f"Bearer {other_token}"}

    assert client.get("/dock", headers=owner_headers).json()[0]["id"] == job_id
    assert client.get("/dock", headers=other_headers).json() == []
    assert client.get(f"/dock/{job_id}", headers=other_headers).status_code == 404
    assert client.get(f"/vaccine/projects/{project_id}", headers=other_headers).status_code == 404
    assert client.get("/chemistry/library", headers=owner_headers).json()[0]["id"] == compound_id
    assert client.get("/chemistry/library", headers=other_headers).json() == []
    assert client.get(f"/chemistry/library/{compound_id}", headers=other_headers).status_code == 404

    record = {
        "rare_disease_name": "Example rare disease",
        "evidence_type": "review",
        "source_title": "Example research source",
        "source_url": "https://example.org/research",
        "evidence_summary": "A test record with explicit provenance.",
        "limitations": "Test data only; no efficacy or clinical claim.",
    }
    created = client.post("/rdplmi/records", json_body=record, headers=owner_headers)
    assert created.status_code == 201
    record_id = created.json()["id"]
    assert client.get(f"/rdplmi/records/{record_id}", headers=other_headers).status_code == 404
    assert client.get("/rdplmi/records", headers=other_headers).json() == []
    assert client.get(f"/rdplmi/records/{record_id}").status_code == 401


def test_queued_docking_cancellation_is_owner_scoped_and_race_safe(api_client) -> None:
    client, sessions = api_client
    with sessions() as db:
        owner = make_user(db, "cancel-owner@example.org")
        other = make_user(db, "cancel-other@example.org")
        cancellable = DockingJob(
            user_id=owner.id,
            protein_name="Target",
            ligand_name="Ligand A",
            work_dir="/test/job-a",
            status=JobStatus.queued,
        )
        claimed = DockingJob(
            user_id=owner.id,
            protein_name="Target",
            ligand_name="Ligand B",
            work_dir="/test/job-b",
            status=JobStatus.queued,
        )
        db.add_all([cancellable, claimed])
        db.commit()
        cancellable_id, claimed_id = cancellable.id, claimed.id
        owner_id, other_id = owner.id, other.id

    owner_headers = {"Authorization": f"Bearer {create_access_token(str(owner_id))}"}
    other_headers = {"Authorization": f"Bearer {create_access_token(str(other_id))}"}
    cancel_path = f"/dock/{cancellable_id}"
    assert client.request("DELETE", cancel_path, headers=other_headers).status_code == 404
    assert client.request("DELETE", cancel_path).status_code == 401

    canceled = client.request("DELETE", cancel_path, headers=owner_headers)
    assert canceled.status_code == 200
    assert canceled.json()["status"] == "canceled"
    with sessions() as db:
        assert claim_queued_job(db, cancellable_id) is None

    with sessions() as db:
        assert claim_queued_job(db, claimed_id).status == JobStatus.running
    running_cancel = client.request("DELETE", f"/dock/{claimed_id}", headers=owner_headers)
    assert running_cancel.status_code == 409
    with sessions() as db:
        assert db.get(DockingJob, claimed_id).status == JobStatus.running


def test_running_docking_job_cancel_api_terminates_registered_subprocess(api_client) -> None:
    client, sessions = api_client
    with sessions() as db:
        owner = make_user(db, "running-cancel-owner@example.org")
        job = DockingJob(
            user_id=owner.id,
            protein_name="Target",
            ligand_name="Ligand",
            work_dir="/test/running-job",
            status=JobStatus.running,
        )
        db.add(job)
        db.commit()
        job_id, owner_id = job.id, owner.id

    headers = {"Authorization": f"Bearer {create_access_token(str(owner_id))}"}
    pipeline = DockingPipeline(SimpleNamespace(job_timeout_seconds=30))
    pipeline.job_id = job_id
    errors = []

    def run_long_command() -> None:
        try:
            pipeline._run_command(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                "API cancellation test command",
            )
        except Exception as exc:
            errors.append(exc)

    worker = threading.Thread(target=run_long_command)
    worker.start()
    deadline = time.monotonic() + 5
    try:
        while time.monotonic() < deadline and worker.is_alive():
            if job_id in docking_service._RUNNING_PROCESSES:
                break
            time.sleep(0.01)
        assert job_id in docking_service._RUNNING_PROCESSES

        response = client.request("DELETE", f"/dock/{job_id}", headers=headers)

        assert response.status_code == 200
        assert response.json()["status"] == "canceled"
        worker.join(timeout=5)
        assert not worker.is_alive()
        assert len(errors) == 1
        assert isinstance(errors[0], DockingCancelledError)
        with sessions() as db:
            assert db.get(DockingJob, job_id).status is JobStatus.canceled
    finally:
        if worker.is_alive():
            docking_service.cancel_running_process(job_id)
            worker.join(timeout=5)
        docking_service.clear_job_cancellation(job_id)


def test_batch_docking_multipart_api_returns_persisted_grouped_jobs(api_client, tmp_path, monkeypatch) -> None:
    client, sessions = api_client
    with sessions() as db:
        user = make_user(db, "batch-api-owner@example.org")
        user_id = user.id

    settings = SimpleNamespace(
        storage_dir=tmp_path,
        max_parallel_cpu=2,
        upload_limit_bytes=1024 * 1024,
        max_upload_mb=1,
        free_monthly_jobs=5,
        pro_monthly_jobs=100,
        lab_monthly_jobs=1000,
    )
    monkeypatch.setattr(docking_router, "get_settings", lambda: settings)
    monkeypatch.setattr(files_service, "get_settings", lambda: settings)
    monkeypatch.setattr(subscriptions_service, "get_settings", lambda: settings)
    monkeypatch.setattr(docking_router, "execute_docking_job", lambda _job_id: None)

    boundary = "molidock-batch-boundary"
    parts = [
        ("protein_file", "receptor.pdbqt", b"receptor contents"),
        ("ligand_files", "first.sdf", b"first ligand"),
        ("ligand_files", "second.sdf", b"second ligand"),
    ]
    body = bytearray()
    for field, filename, content in parts:
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(
            f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'.encode()
        )
        body.extend(b"Content-Type: application/octet-stream\r\n\r\n")
        body.extend(content)
        body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())

    token = create_access_token(str(user_id))
    response = client.post(
        "/dock/batch",
        raw_body=bytes(body),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )

    assert response.status_code == 202
    payload = response.json()
    assert payload["submitted_count"] == 2
    assert len(payload["jobs"]) == 2
    assert {job["batch_id"] for job in payload["jobs"]} == {payload["batch_id"]}
    assert {job["batch_index"] for job in payload["jobs"]} == {1, 2}
    assert {job["status"] for job in payload["jobs"]} == {"queued"}
    with sessions() as db:
        rows = db.query(DockingJob).filter(DockingJob.user_id == user_id).all()
        assert len(rows) == 2
        assert all(row.input_json["batch_size"] == 2 for row in rows)


def test_compound_screening_filters_descriptors_and_is_owner_scoped(api_client) -> None:
    client, sessions = api_client
    with sessions() as db:
        owner = make_user(db, "screen-owner@example.org")
        other = make_user(db, "screen-other@example.org")
        matching = CompoundRecord(
            user_id=owner.id,
            name="Within thresholds",
            input_smiles="CCO",
            canonical_smiles="CCO",
            descriptor_json={"molecular_weight_g_mol": 46.07, "logp": -0.0, "tpsa_angstrom2": 20.23,
                             "h_bond_donors": 1, "h_bond_acceptors": 1, "rotatable_bonds": 0},
        )
        excluded = CompoundRecord(
            user_id=owner.id,
            name="Above threshold",
            input_smiles="CCCCCC",
            canonical_smiles="CCCCCC",
            descriptor_json={"molecular_weight_g_mol": 86.18, "logp": 2.6, "tpsa_angstrom2": 0,
                             "h_bond_donors": 0, "h_bond_acceptors": 0, "rotatable_bonds": 3},
        )
        malformed_metadata = CompoundRecord(
            user_id=owner.id,
            name="Malformed descriptor metadata",
            input_smiles="CCO",
            canonical_smiles="CCO.C",
            descriptor_json={"molecular_weight_g_mol": 46.07, "logp": "not-a-number",
                             "h_bond_donors": 1},
        )
        foreign = CompoundRecord(
            user_id=other.id,
            name="Other user compound",
            input_smiles="CCO",
            canonical_smiles="CCO",
            descriptor_json={"molecular_weight_g_mol": 46.07, "logp": 0, "tpsa_angstrom2": 20.23,
                             "h_bond_donors": 1, "h_bond_acceptors": 1, "rotatable_bonds": 0},
        )
        db.add_all([matching, excluded, malformed_metadata, foreign])
        db.commit()
        owner_id = owner.id
        other_id = other.id

    owner_headers = {"Authorization": f"Bearer {create_access_token(str(owner_id))}"}
    other_headers = {"Authorization": f"Bearer {create_access_token(str(other_id))}"}
    path = "/chemistry/screen?max_molecular_weight=50&max_h_bond_donors=2&max_logp=1"
    response = client.get(path, headers=owner_headers)
    assert response.status_code == 200
    payload = response.json()
    assert [row["name"] for row in payload["results"]] == ["Within thresholds"]
    assert payload["method"]["type"] == "explicit descriptor threshold filtering"
    assert "not an ADMET" in payload["method"]["limitations"]
    other_results = client.get(path, headers=other_headers).json()["results"]
    assert [row["name"] for row in other_results] == ["Other user compound"]
    assert client.get("/chemistry/screen", headers=owner_headers).status_code == 400


def test_failed_docking_upload_leaves_no_job_or_partial_workspace(api_client, tmp_path, monkeypatch) -> None:
    _, sessions = api_client
    with sessions() as db:
        user = make_user(db, "upload-failure@example.org")
        monkeypatch.setattr(
            docking_router,
            "get_settings",
            lambda: SimpleNamespace(storage_dir=tmp_path, max_parallel_cpu=1),
        )
        with pytest.raises(HTTPException) as error:
            asyncio.run(docking_router.create_docking_job(
                background_tasks=BackgroundTasks(),
                protein_name="Target",
                ligand_name="Invalid ligand",
                center_x=0,
                center_y=0,
                center_z=0,
                size_x=20,
                size_y=20,
                size_z=20,
                exhaustiveness=16,
                num_modes=10,
                seed=None,
                ligand_smiles="",
                protein_file=UploadFile(filename="target.pdb", file=BytesIO(b"ATOM test\n")),
                ligand_file=UploadFile(filename="payload.exe", file=BytesIO(b"invalid")),
                db=db,
                user=user,
            ))
        assert error.value.status_code == 400
        db.rollback()
        assert db.query(DockingJob).filter(DockingJob.user_id == user.id).count() == 0
        jobs_dir = tmp_path / "jobs"
        assert not jobs_dir.exists() or list(jobs_dir.iterdir()) == []


def test_smiles_docking_submission_persists_input_hash_provenance(api_client, tmp_path, monkeypatch) -> None:
    _, sessions = api_client
    with sessions() as db:
        user = make_user(db, "smiles-docking@example.org")
        monkeypatch.setattr(
            docking_router,
            "get_settings",
            lambda: SimpleNamespace(storage_dir=tmp_path, max_parallel_cpu=2),
        )
        response = asyncio.run(docking_router.create_docking_job(
            background_tasks=BackgroundTasks(),
            protein_name="Target",
            ligand_name="Ethanol",
            center_x=1,
            center_y=2,
            center_z=3,
            size_x=20,
            size_y=20,
            size_z=20,
            exhaustiveness=16,
            num_modes=10,
            seed=123456,
            ligand_smiles="CCO",
            protein_file=UploadFile(filename="target.pdbqt", file=BytesIO(b"ATOM receptor\n")),
            ligand_file=None,
            db=db,
            user=user,
        ))
        job = db.get(DockingJob, response.id)
        assert job is not None
        ligand_bytes = Path(job.input_json["ligand_path"]).read_bytes()
        assert ligand_bytes.splitlines() == [b"CCO"]
        assert job.input_json["ligand_sha256"] == hashlib.sha256(ligand_bytes).hexdigest()
        assert job.input_json["protein_sha256"]
        assert job.input_json["seed"] == 123456
        assert response.seed == 123456


def test_auto_docking_persists_prepared_input_hashes_and_single_job_record(api_client, tmp_path, monkeypatch) -> None:
    _, sessions = api_client
    receptor = tmp_path / "prepared-receptor.pdbqt"
    ligand = tmp_path / "prepared-ligand.pdbqt"
    receptor.write_bytes(b"prepared receptor bytes")
    ligand.write_bytes(b"prepared ligand bytes")
    prepared = {
        "protein": {"pdb_id": "1ABC", "receptor_pdbqt": str(receptor)},
        "compound": {"ligand_pdbqt": str(ligand)},
        "grid": {
            "center_x": 1.0, "center_y": 2.0, "center_z": 3.0,
            "size_x": 20.0, "size_y": 20.0, "size_z": 20.0,
        },
    }
    monkeypatch.setattr(auto_router, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path, max_parallel_cpu=2))
    monkeypatch.setattr(auto_router, "_prepare_auto_inputs", lambda **_kwargs: prepared)

    with sessions() as db:
        user = make_user(db, "auto-job@example.org")
        response = auto_router.auto_dock(
            protein="kinase",
            compound="ethanol",
            background_tasks=BackgroundTasks(),
            db=db,
            user=user,
        )
        job = db.get(DockingJob, response.id)
        assert job is not None
        assert job.work_dir == str(tmp_path / "jobs" / job.id)
        assert job.input_json["protein_sha256"] == hashlib.sha256(receptor.read_bytes()).hexdigest()
        assert job.input_json["ligand_sha256"] == hashlib.sha256(ligand.read_bytes()).hexdigest()
        assert job.input_json["seed"] == derive_vina_seed(job.id, job.input_json)
        assert response.seed == job.input_json["seed"]
        assert db.query(DockingJob).filter(DockingJob.user_id == user.id).count() == 1


def test_auto_dock_api_authenticates_queues_job_and_enforces_owner_isolation(api_client, tmp_path, monkeypatch) -> None:
    client, sessions = api_client
    receptor = tmp_path / "prepared-receptor.pdbqt"
    ligand = tmp_path / "prepared-ligand.pdbqt"
    receptor.write_bytes(b"prepared receptor bytes")
    ligand.write_bytes(b"prepared ligand bytes")
    monkeypatch.setattr(
        auto_router,
        "get_settings",
        lambda: SimpleNamespace(storage_dir=tmp_path, max_parallel_cpu=2),
    )
    monkeypatch.setattr(
        auto_router,
        "_prepare_auto_inputs",
        lambda **_kwargs: {
            "protein": {"pdb_id": "1ABC", "receptor_pdbqt": str(receptor)},
            "compound": {"ligand_pdbqt": str(ligand)},
            "grid": {
                "center_x": 1.0, "center_y": 2.0, "center_z": 3.0,
                "size_x": 20.0, "size_y": 20.0, "size_z": 20.0,
            },
        },
    )
    monkeypatch.setattr(auto_router, "execute_docking_job", lambda _job_id: None)

    assert client.post("/auto/dock?protein=kinase&compound=ethanol").status_code == 401
    with sessions() as db:
        owner = make_user(db, "auto-api-owner@example.org")
        other = make_user(db, "auto-api-other@example.org")
        owner_token = create_access_token(str(owner.id))
        other_token = create_access_token(str(other.id))

    response = client.post(
        "/auto/dock?protein=kinase&compound=ethanol",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert response.status_code == 202
    payload = response.json()
    assert payload["protein_name"] == "1ABC"
    assert payload["ligand_name"] == "ethanol"
    assert "work_dir" not in payload
    assert "input_json" not in payload
    assert client.get(
        f"/dock/{payload['id']}",
        headers={"Authorization": f"Bearer {other_token}"},
    ).status_code == 404
    assert client.get(
        f"/dock/{payload['id']}",
        headers={"Authorization": f"Bearer {owner_token}"},
    ).status_code == 200


def test_compound_library_create_search_duplicate_and_delete(api_client, monkeypatch) -> None:
    from app.routers import chemistry

    client, sessions = api_client
    with sessions() as db:
        owner = make_user(db, "library-owner@example.org")
        other = make_user(db, "library-other@example.org")
        owner_id, other_id = owner.id, other.id

    monkeypatch.setattr(
        chemistry,
        "calculate_chemistry_descriptors",
        lambda smiles: {
            "canonical_smiles": smiles.strip(),
            "molecular_formula": "C2H6O",
            "heavy_atom_count": 3,
            "method": {"software": "RDKit", "version": "test-double"},
        },
    )
    owner_headers = {"Authorization": f"Bearer {create_access_token(str(owner_id))}"}
    other_headers = {"Authorization": f"Bearer {create_access_token(str(other_id))}"}
    payload = {"name": "Ethanol", "smiles": "CCO", "source": "reference", "source_identifier": "CID:702"}

    created = client.post("/chemistry/library", json_body=payload, headers=owner_headers)
    assert created.status_code == 201
    compound_id = created.json()["id"]
    assert created.json()["canonical_smiles"] == "CCO"
    assert created.json()["descriptor_json"]["molecular_formula"] == "C2H6O"

    assert client.get("/chemistry/library?search=ethanol", headers=owner_headers).json()[0]["id"] == compound_id
    assert client.get("/chemistry/library", headers=other_headers).json() == []
    assert client.get(f"/chemistry/library/{compound_id}", headers=other_headers).status_code == 404
    assert client.post("/chemistry/library", json_body=payload, headers=owner_headers).status_code == 409

    deleted = client.request("DELETE", f"/chemistry/library/{compound_id}", headers=owner_headers)
    assert deleted.status_code == 204
    assert client.get("/chemistry/library", headers=owner_headers).json() == []


def test_compound_library_persists_real_rdkit_descriptors(api_client) -> None:
    from fastapi import HTTPException
    from app.services.chemistry import _rdkit

    try:
        _rdkit()
    except HTTPException as exc:
        pytest.skip(f"RDKit cannot load in this runtime: {exc.detail}")

    client, sessions = api_client
    with sessions() as db:
        user = make_user(db, "rdkit-library-owner@example.org")
        user_id = user.id

    headers = {"Authorization": f"Bearer {create_access_token(str(user_id))}"}
    response = client.post(
        "/chemistry/library",
        json_body={"name": "Ethanol", "smiles": "CCO", "source": "reference", "source_identifier": "CID:702"},
        headers=headers,
    )

    assert response.status_code == 201
    record = response.json()
    assert record["canonical_smiles"] == "CCO"
    assert record["descriptor_json"]["molecular_formula"] == "C2H6O"
    assert record["descriptor_json"]["molecular_weight_g_mol"] == pytest.approx(46.069, abs=0.01)
    assert record["descriptor_json"]["method"]["software"] == "RDKit"
    with sessions() as db:
        persisted = db.get(CompoundRecord, record["id"])
        assert persisted is not None
        assert persisted.user_id == user_id
        assert persisted.descriptor_json["canonical_smiles"] == "CCO"


def test_admet_endpoint_returns_method_version_and_rule_thresholds(api_client) -> None:
    from fastapi import HTTPException
    from app.services.chemistry import _rdkit

    try:
        _rdkit()
    except HTTPException as exc:
        pytest.skip(f"RDKit cannot load in this runtime: {exc.detail}")

    client, sessions = api_client
    with sessions() as db:
        user = make_user(db, "admet-owner@example.org")
        user_id = user.id

    response = client.post(
        "/admet",
        data={"smiles": "CCO"},
        headers={"Authorization": f"Bearer {create_access_token(str(user_id))}"},
    )

    assert response.status_code == 200
    result = response.json()
    assert result["molecular_weight"] == pytest.approx(46.069, abs=0.01)
    assert result["method"].startswith("RDKit molecular descriptors")
    assert result["software_version"]
    assert result["thresholds"]["lipinski_molecular_weight_max_g_mol"] == 500
    assert any("not a clinical" in note for note in result["notes"])


def test_admet_endpoint_rejects_overlong_smiles_before_rdkit(api_client, monkeypatch) -> None:
    from app.routers import admet

    client, sessions = api_client
    with sessions() as db:
        user = make_user(db, "admet-size-owner@example.org")
        user_id = user.id

    monkeypatch.setattr(admet, "predict_admet", lambda *_args: pytest.fail("oversized SMILES reached RDKit"))
    response = client.post(
        "/admet",
        data={"smiles": "C" * 4001},
        headers={"Authorization": f"Bearer {create_access_token(str(user_id))}"},
    )

    assert response.status_code == 422


def test_password_hashing_and_verification() -> None:
    stored = hash_password("correct horse battery staple")
    assert stored.startswith("bcrypt_sha256$")
    assert verify_password("correct horse battery staple", stored)
    assert not verify_password("incorrect", stored)
    assert not verify_password("password", "not-a-bcrypt-hash")
    assert not verify_password("password", "bcrypt_sha256$malformed")


def test_stripe_webhook_requires_valid_signature_and_applies_cancel(api_client, monkeypatch) -> None:
    from app.models import Plan
    from app.routers import billing

    client, sessions = api_client
    with sessions() as db:
        user = User(
            email="stripe-owner@example.org",
            password_hash="test",
            plan=Plan.pro,
            stripe_customer_id="cus-local-test",
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        user_id = user.id

    secret = "whsec_local_test_only"
    monkeypatch.setattr(
        billing,
        "get_settings",
        lambda: type(
            "TestSettings",
            (),
            {
                "stripe_secret_key": "sk_test_local_only",
                "stripe_webhook_secret": secret,
                "stripe_pro_price_id": "price_pro_test",
                "stripe_lab_price_id": "price_lab_test",
            },
        )(),
    )
    token = create_access_token(str(user_id))
    headers = {"Authorization": f"Bearer {token}"}
    timestamp = int(time.time())
    event = {
        "id": "evt_local_test",
        "object": "event",
        "type": "customer.subscription.deleted",
        "created": timestamp,
        "data": {
            "object": {
                "object": "subscription",
                "id": "sub_local_test",
                "customer": "cus-local-test",
                "metadata": {"user_id": str(user_id)},
            }
        },
    }
    body = json.dumps(event, separators=(",", ":")).encode()
    signed = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()

    invalid = client.post(
        "/billing/webhook",
        raw_body=body,
        headers={**headers, "Stripe-Signature": f"t={timestamp},v1=invalid"},
    )
    assert invalid.status_code == 400

    accepted = client.post(
        "/billing/webhook",
        raw_body=body,
        headers={**headers, "Stripe-Signature": f"t={timestamp},v1={signed}"},
    )
    assert accepted.status_code == 200
    assert accepted.json() == {"received": True, "duplicate": False}

    replayed = client.post(
        "/billing/webhook",
        raw_body=body,
        headers={**headers, "Stripe-Signature": f"t={timestamp},v1={signed}"},
    )
    assert replayed.status_code == 200
    assert replayed.json() == {"received": True, "duplicate": True}
    with sessions() as db:
        refreshed = db.get(User, user_id)
        assert refreshed.plan is Plan.free
        assert db.query(StripeWebhookEvent).filter_by(event_id="evt_local_test").count() == 1
