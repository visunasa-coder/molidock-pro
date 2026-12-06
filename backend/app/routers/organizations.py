"""Minimal organization membership and role management API.

Organization membership does not implicitly grant access to individually owned
research resources. Resource sharing requires separate, explicit integration.
"""

from datetime import datetime, timezone
import re

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import Organization, OrganizationAuditEvent, OrganizationMembership, User


router = APIRouter(prefix="/organizations", tags=["organizations"])
VALID_ROLES = {"owner", "admin", "researcher", "viewer"}
MANAGER_ROLES = {"owner", "admin"}
EMAIL_RE = re.compile(r"^[^\s@]{1,64}@[^\s@]{1,255}$")


class OrganizationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=160)


class MemberAdd(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=320)
    role: str = Field(default="researcher", min_length=1, max_length=16)


class MemberRoleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str = Field(min_length=1, max_length=16)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _membership(db: Session, organization_id: str, user_id: int) -> OrganizationMembership:
    row = db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == organization_id,
        OrganizationMembership.user_id == user_id,
    ))
    # Conceal whether an organization exists from non-members.
    if row is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    return row


def _require_manager(actor: OrganizationMembership) -> None:
    if actor.role not in MANAGER_ROLES:
        raise HTTPException(status_code=403, detail="Organization owner or admin role required")


def _member_payload(db: Session, membership: OrganizationMembership) -> dict:
    user = db.get(User, membership.user_id)
    if user is None:
        # Foreign-key constraints should make this unreachable, but fail closed.
        raise HTTPException(status_code=409, detail="Organization member account is unavailable")
    return {
        "user_id": membership.user_id,
        "full_name": user.full_name,
        "role": membership.role,
        "joined_at": membership.created_at,
    }


def _audit(
    db: Session,
    *,
    organization_id: str,
    actor_id: int,
    target_id: int | None,
    action: str,
    before: str | None = None,
    after: str | None = None,
) -> None:
    db.add(OrganizationAuditEvent(
        organization_id=organization_id,
        actor_user_id=actor_id,
        target_user_id=target_id,
        action=action,
        role_before=before,
        role_after=after,
        created_at=_now(),
    ))


def _validate_role(role: str) -> str:
    value = role.strip().lower()
    if value not in VALID_ROLES:
        raise HTTPException(status_code=422, detail="Role must be owner, admin, researcher, or viewer")
    return value


def _authorize_target_change(actor: OrganizationMembership, target: OrganizationMembership, new_role: str | None) -> None:
    _require_manager(actor)
    if target.role == "owner":
        raise HTTPException(status_code=409, detail="Owner role cannot be changed or removed through this API")
    if new_role == "owner":
        raise HTTPException(status_code=422, detail="Ownership transfer is not supported by this API")
    if actor.role == "admin":
        if target.role == "admin" or new_role == "admin":
            raise HTTPException(status_code=403, detail="Admins may manage researcher and viewer memberships only")


@router.post("", status_code=status.HTTP_201_CREATED)
def create_organization(
    payload: OrganizationCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Organization name cannot be blank")
    organization = Organization(name=name, created_by_user_id=user.id, created_at=_now())
    try:
        db.add(organization)
        db.flush()
        membership = OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role="owner",
            created_at=_now(),
            updated_at=_now(),
        )
        db.add(membership)
        _audit(db, organization_id=organization.id, actor_id=user.id, target_id=user.id,
               action="organization_created", after="owner")
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Could not create organization") from None
    db.refresh(organization)
    return {"id": organization.id, "name": organization.name, "created_at": organization.created_at, "role": "owner"}


@router.get("")
def list_my_organizations(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    rows = db.execute(
        select(OrganizationMembership, Organization)
        .join(Organization, Organization.id == OrganizationMembership.organization_id)
        .where(OrganizationMembership.user_id == user.id)
        .order_by(Organization.created_at.desc())
    ).all()
    return {"organizations": [
        {"id": organization.id, "name": organization.name, "created_at": organization.created_at, "role": membership.role}
        for membership, organization in rows
    ]}


@router.get("/{organization_id}")
def get_organization(
    organization_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    membership = _membership(db, organization_id, user.id)
    organization = db.get(Organization, organization_id)
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    return {"id": organization.id, "name": organization.name, "created_at": organization.created_at, "role": membership.role}


@router.get("/{organization_id}/members")
def list_members(
    organization_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    _membership(db, organization_id, user.id)
    memberships = db.scalars(
        select(OrganizationMembership)
        .where(OrganizationMembership.organization_id == organization_id)
        .order_by(OrganizationMembership.created_at.asc(), OrganizationMembership.id.asc())
    ).all()
    return {"members": [_member_payload(db, membership) for membership in memberships]}


@router.post("/{organization_id}/members", status_code=status.HTTP_201_CREATED)
def add_member(
    organization_id: str,
    payload: MemberAdd,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    actor = _membership(db, organization_id, user.id)
    _require_manager(actor)
    role = _validate_role(payload.role)
    if role == "owner":
        raise HTTPException(status_code=422, detail="Ownership transfer is not supported by this API")
    if actor.role == "admin" and role == "admin":
        raise HTTPException(status_code=403, detail="Admins cannot appoint other admins")
    email = payload.email.strip().lower()
    if len(email) > 320 or not EMAIL_RE.fullmatch(email):
        raise HTTPException(status_code=422, detail="Provide a valid registered user email")
    target_user = db.scalar(select(User).where(User.email == email, User.is_active.is_(True)))
    if target_user is None:
        raise HTTPException(status_code=404, detail="Registered active user not found")
    existing = db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == organization_id,
        OrganizationMembership.user_id == target_user.id,
    ))
    if existing is not None:
        raise HTTPException(status_code=409, detail="User is already an organization member")
    membership = OrganizationMembership(
        organization_id=organization_id, user_id=target_user.id, role=role,
        created_at=_now(), updated_at=_now(),
    )
    db.add(membership)
    _audit(db, organization_id=organization_id, actor_id=user.id, target_id=target_user.id,
           action="member_added", after=role)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Could not add member") from None
    db.refresh(membership)
    return _member_payload(db, membership)


@router.patch("/{organization_id}/members/{target_user_id}")
def update_member_role(
    organization_id: str,
    target_user_id: int,
    payload: MemberRoleUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    actor = _membership(db, organization_id, user.id)
    target = db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == organization_id,
        OrganizationMembership.user_id == target_user_id,
    ))
    if target is None:
        raise HTTPException(status_code=404, detail="Organization member not found")
    new_role = _validate_role(payload.role)
    _authorize_target_change(actor, target, new_role)
    if target.role == new_role:
        return _member_payload(db, target)
    previous_role = target.role
    target.role = new_role
    target.updated_at = _now()
    _audit(db, organization_id=organization_id, actor_id=user.id, target_id=target_user_id,
           action="member_role_changed", before=previous_role, after=new_role)
    db.commit()
    db.refresh(target)
    return _member_payload(db, target)


@router.delete("/{organization_id}/members/{target_user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(
    organization_id: str,
    target_user_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    actor = _membership(db, organization_id, user.id)
    target = db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == organization_id,
        OrganizationMembership.user_id == target_user_id,
    ))
    if target is None:
        raise HTTPException(status_code=404, detail="Organization member not found")
    _authorize_target_change(actor, target, None)
    _audit(db, organization_id=organization_id, actor_id=user.id, target_id=target_user_id,
           action="member_removed", before=target.role)
    db.delete(target)
    db.commit()


@router.get("/{organization_id}/audit-events")
def list_audit_events(
    organization_id: str,
    limit: int = Query(default=100, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    actor = _membership(db, organization_id, user.id)
    _require_manager(actor)
    events = db.scalars(
        select(OrganizationAuditEvent)
        .where(OrganizationAuditEvent.organization_id == organization_id)
        .order_by(OrganizationAuditEvent.id.desc())
        .limit(limit)
    ).all()
    return {"events": [{
        "id": event.id,
        "actor_user_id": event.actor_user_id,
        "target_user_id": event.target_user_id,
        "action": event.action,
        "role_before": event.role_before,
        "role_after": event.role_after,
        "created_at": event.created_at,
    } for event in events]}
