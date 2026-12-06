from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import DockingJob, Plan, User


def monthly_job_limit(user: User) -> int:
    settings = get_settings()
    limits = {
        Plan.free: settings.free_monthly_jobs,
        Plan.pro: settings.pro_monthly_jobs,
        Plan.lab: settings.lab_monthly_jobs,
        Plan.enterprise: 10**9,
    }
    return limits[user.plan]


def month_start_utc() -> datetime:
    now = datetime.now(timezone.utc)
    return datetime(now.year, now.month, 1, tzinfo=timezone.utc)


def count_jobs_this_month(db: Session, user: User) -> int:
    statement = (
        select(func.count(DockingJob.id))
        .where(DockingJob.user_id == user.id)
        .where(DockingJob.created_at >= month_start_utc())
    )
    return int(db.execute(statement).scalar_one())


def ensure_can_start_job(db: Session, user: User) -> None:
    ensure_can_start_jobs(db, user, requested_jobs=1)


def check_can_start_job(db: Session, user: User) -> None:
    check_can_start_jobs(db, user, requested_jobs=1)


def check_can_start_jobs(db: Session, user: User, *, requested_jobs: int) -> None:
    """Fast, non-locking quota preflight; final enforcement must lock and recheck."""
    if requested_jobs < 1:
        raise ValueError("requested_jobs must be positive")
    used = count_jobs_this_month(db, user)
    _raise_if_quota_exceeded(
        user,
        used=used,
        requested_jobs=requested_jobs,
        limit=monthly_job_limit(user),
    )


def ensure_can_start_jobs(db: Session, user: User, *, requested_jobs: int) -> None:
    """Lock the owner row, then enforce quota in the same transaction as job insertion."""
    if requested_jobs < 1:
        raise ValueError("requested_jobs must be positive")
    locked_user = db.execute(
        select(User).where(User.id == user.id).with_for_update()
    ).scalar_one_or_none()
    if locked_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User account not found")
    used = count_jobs_this_month(db, locked_user)
    _raise_if_quota_exceeded(
        locked_user,
        used=used,
        requested_jobs=requested_jobs,
        limit=monthly_job_limit(locked_user),
    )


def _raise_if_quota_exceeded(user: User, *, used: int, requested_jobs: int, limit: int) -> None:
    if used + requested_jobs > limit:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=(
                f"Monthly docking quota reached for {user.plan.value} plan "
                f"({used}/{limit} used; {requested_jobs} requested). Upgrade required."
            ),
        )

