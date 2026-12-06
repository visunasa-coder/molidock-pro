from collections.abc import Generator
import asyncio
import json
from urllib.parse import urlsplit

import pytest
from fastapi import FastAPI, Header, HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.deps import get_current_user
from app.database import get_db
from app.models import DockingJob, JobStatus, User
from app.routers import docking, organizations


@pytest.fixture
def organization_context() -> Generator[tuple[Session, dict[str, User]], None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = session_factory()
    users = {
        name: User(email=f"{name}@example.test", full_name=name.title(), password_hash="test-hash")
        for name in ("owner", "admin", "researcher", "viewer", "outsider")
    }
    db.add_all(users.values())
    db.commit()
    yield db, users
    db.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def _create_org(db: Session, owner: User) -> str:
    response = organizations.create_organization(
        organizations.OrganizationCreate(name="  Research Group  "), db=db, user=owner
    )
    assert response["name"] == "Research Group"
    assert response["role"] == "owner"
    return response["id"]


def _add_member(db: Session, organization_id: str, actor: User, target: User, role: str) -> dict:
    return organizations.add_member(
        organization_id,
        organizations.MemberAdd(email=target.email, role=role),
        db=db,
        user=actor,
    )


def _assert_http_status(expected: int, function, *args, **kwargs) -> None:
    with pytest.raises(HTTPException) as exc:
        function(*args, **kwargs)
    assert exc.value.status_code == expected


def _asgi_request(app: FastAPI, method: str, path: str, user_id: int | None, payload: dict | None = None):
    parts = urlsplit(path)
    body = json.dumps(payload).encode("utf-8") if payload is not None else b""
    headers = [(b"accept", b"application/json")]
    if user_id is not None:
        headers.append((b"authorization", f"Bearer {user_id}".encode()))
    if payload is not None:
        headers.append((b"content-type", b"application/json"))
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1", "method": method, "scheme": "http",
        "path": parts.path, "raw_path": parts.path.encode(), "query_string": parts.query.encode(),
        "root_path": "", "headers": headers, "client": ("testclient", 50000),
        "server": ("testserver", 80), "state": {},
    }
    messages = []
    received = False

    async def receive():
        nonlocal received
        if received:
            return {"type": "http.disconnect"}
        received = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        messages.append(message)

    asyncio.run(app(scope, receive, send))
    start = next(message for message in messages if message["type"] == "http.response.start")
    response_body = b"".join(
        message.get("body", b"") for message in messages if message["type"] == "http.response.body"
    )
    return start["status"], json.loads(response_body) if response_body else None


def test_organization_creation_addition_and_audit_are_atomic_and_scoped(organization_context):
    db, users = organization_context
    organization_id = _create_org(db, users["owner"])
    assert _add_member(db, organization_id, users["owner"], users["researcher"], "researcher")["role"] == "researcher"

    organizations_for_researcher = organizations.list_my_organizations(db=db, user=users["researcher"])
    assert [row["id"] for row in organizations_for_researcher["organizations"]] == [organization_id]
    members = organizations.list_members(organization_id, db=db, user=users["researcher"])
    assert {row["role"] for row in members["members"]} == {"owner", "researcher"}

    audit = organizations.list_audit_events(organization_id, limit=100, db=db, user=users["owner"])
    assert [event["action"] for event in reversed(audit["events"])] == ["organization_created", "member_added"]
    assert audit["events"][0]["target_user_id"] == users["researcher"].id
    created_event = audit["events"][-1]
    assert created_event["actor_user_id"] == users["owner"].id
    assert created_event["role_before"] is None
    assert created_event["role_after"] == "owner"

    _assert_http_status(404, organizations.get_organization, organization_id, db=db, user=users["outsider"])
    assert organizations.list_my_organizations(db=db, user=users["outsider"]) == {"organizations": []}


def test_organization_membership_does_not_grant_access_to_private_docking_jobs(organization_context, tmp_path):
    db, users = organization_context
    organization_id = _create_org(db, users["owner"])
    _add_member(db, organization_id, users["owner"], users["viewer"], "viewer")
    private_job = DockingJob(
        id="owner-private-job", user_id=users["owner"].id,
        protein_name="receptor.pdbqt", ligand_name="ligand.pdbqt",
        status=JobStatus.completed, work_dir=str(tmp_path),
    )
    db.add(private_job)
    db.commit()

    _assert_http_status(404, docking.get_job, private_job.id, db=db, user=users["viewer"])
    assert [job.id for job in docking.list_jobs(db=db, user=users["viewer"])] == []
    assert private_job.user_id == users["owner"].id


def test_nonmember_cannot_read_membership_or_audit_for_another_organization(organization_context):
    db, users = organization_context
    organization_id = _create_org(db, users["owner"])
    _assert_http_status(404, organizations.list_members, organization_id, db=db, user=users["outsider"])
    _assert_http_status(404, organizations.list_audit_events, organization_id, db=db, user=users["outsider"])


def test_viewer_and_researcher_cannot_manage_members_or_read_audit(organization_context):
    db, users = organization_context
    organization_id = _create_org(db, users["owner"])
    _add_member(db, organization_id, users["owner"], users["researcher"], "researcher")
    _add_member(db, organization_id, users["owner"], users["viewer"], "viewer")

    _assert_http_status(
        403,
        organizations.add_member,
        organization_id,
        organizations.MemberAdd(email=users["outsider"].email, role="viewer"),
        db=db,
        user=users["viewer"],
    )
    _assert_http_status(403, organizations.list_audit_events, organization_id, db=db, user=users["researcher"])


def test_admin_scope_and_owner_transfer_fail_closed(organization_context):
    db, users = organization_context
    organization_id = _create_org(db, users["owner"])
    _add_member(db, organization_id, users["owner"], users["admin"], "admin")
    _add_member(db, organization_id, users["owner"], users["researcher"], "researcher")

    _assert_http_status(
        403,
        organizations.update_member_role,
        organization_id,
        users["researcher"].id,
        organizations.MemberRoleUpdate(role="admin"),
        db=db,
        user=users["admin"],
    )
    _assert_http_status(
        409,
        organizations.update_member_role,
        organization_id,
        users["owner"].id,
        organizations.MemberRoleUpdate(role="viewer"),
        db=db,
        user=users["admin"],
    )
    _assert_http_status(
        422,
        organizations.update_member_role,
        organization_id,
        users["researcher"].id,
        organizations.MemberRoleUpdate(role="owner"),
        db=db,
        user=users["owner"],
    )

    updated = organizations.update_member_role(
        organization_id, users["researcher"].id,
        organizations.MemberRoleUpdate(role="viewer"), db=db, user=users["owner"],
    )
    assert updated["role"] == "viewer"
    role_change_events = organizations.list_audit_events(
        organization_id, limit=100, db=db, user=users["owner"]
    )["events"]
    role_change = next(event for event in role_change_events if event["action"] == "member_role_changed")
    assert role_change["actor_user_id"] == users["owner"].id
    assert role_change["target_user_id"] == users["researcher"].id
    assert (role_change["role_before"], role_change["role_after"]) == ("researcher", "viewer")
    assert organizations.remove_member(
        organization_id, users["researcher"].id, db=db, user=users["owner"]
    ) is None
    audit = organizations.list_audit_events(organization_id, limit=100, db=db, user=users["owner"])
    assert {event["action"] for event in audit["events"]} >= {"member_role_changed", "member_removed"}


def test_unregistered_user_duplicates_invalid_roles_and_extra_fields_are_rejected(organization_context):
    db, users = organization_context
    organization_id = _create_org(db, users["owner"])
    _assert_http_status(
        404,
        organizations.add_member,
        organization_id,
        organizations.MemberAdd(email="not-registered@example.test", role="viewer"),
        db=db,
        user=users["owner"],
    )
    _assert_http_status(
        422,
        organizations.add_member,
        organization_id,
        organizations.MemberAdd(email=users["viewer"].email, role="superuser"),
        db=db,
        user=users["owner"],
    )
    _add_member(db, organization_id, users["owner"], users["viewer"], "viewer")
    _assert_http_status(
        409,
        organizations.add_member,
        organization_id,
        organizations.MemberAdd(email=users["viewer"].email, role="viewer"),
        db=db,
        user=users["owner"],
    )
    with pytest.raises(ValidationError):
        organizations.OrganizationCreate(name="Another", owner_user_id=users["outsider"].id)


def test_http_routes_enforce_authentication_and_viewer_role(tmp_path):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with session_factory() as db:
        owner = User(email="route-owner@example.test", full_name="Owner", password_hash="x")
        viewer = User(email="route-viewer@example.test", full_name="Viewer", password_hash="x")
        outsider = User(email="route-outsider@example.test", full_name="Outsider", password_hash="x")
        db.add_all([owner, viewer, outsider])
        db.commit()
        user_ids = {"owner": owner.id, "viewer": viewer.id, "outsider": outsider.id}

    app = FastAPI()
    app.include_router(organizations.router)

    def override_db():
        with session_factory() as db:
            yield db

    def override_user(authorization: str | None = Header(default=None)):
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Invalid authentication token")
        try:
            user_id = int(authorization.removeprefix("Bearer "))
        except ValueError:
            raise HTTPException(status_code=401, detail="Invalid authentication token") from None
        with session_factory() as db:
            user = db.get(User, user_id)
            if user is None:
                raise HTTPException(status_code=401, detail="Invalid authentication token")
            db.expunge(user)
            return user

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    try:
        unauthenticated_status, _ = _asgi_request(app, "GET", "/organizations", None)
        assert unauthenticated_status == 401
        status_code, created = _asgi_request(
            app, "POST", "/organizations", user_ids["owner"], {"name": "Route Test"}
        )
        assert status_code == 201
        organization_id = created["id"]
        status_code, _ = _asgi_request(
            app,
            "POST",
            f"/organizations/{organization_id}/members",
            user_ids["owner"],
            {"email": "route-viewer@example.test", "role": "viewer"},
        )
        assert status_code == 201
        status_code, _ = _asgi_request(
            app,
            "POST",
            f"/organizations/{organization_id}/members",
            user_ids["viewer"],
            {"email": "route-outsider@example.test", "role": "viewer"},
        )
        assert status_code == 403
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()
