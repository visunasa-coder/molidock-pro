from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.services import data_lifecycle
from app.services.storage_accounting import storage_snapshot
from app.services.scientific_data_gateway import automatic_compatible_search, federated_search


router = APIRouter(
    prefix="/data-gateway",
    tags=["Scientific Data Gateway"],
    dependencies=[Depends(get_current_user)],
)


@router.get("/search")
def search_scientific_data(
    query: str = Query(..., min_length=1, max_length=200),
    providers: list[str] = Query(default=["pubmed", "ncbi_proteins", "rcsb_pdb", "pubchem", "chembl", "lotus"]),
    page: int = Query(default=1, ge=1, le=2),
    limit: int = Query(default=10, ge=1, le=10),
    _user: User = Depends(get_current_user),
) -> dict:
    """Search selected official adapters without downloading complete datasets."""
    try:
        return federated_search(query, providers=providers, page=page, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.get("/auto-search")
def search_with_compatible_provider_fallback(
    query: str = Query(..., min_length=1, max_length=200),
    operation: Literal["literature_search"] = "literature_search",
    preferred_provider: Literal["pubmed", "europe_pmc", "crossref", "openalex"] = "pubmed",
    page: int = Query(default=1, ge=1, le=2),
    limit: int = Query(default=10, ge=1, le=10),
    _user: User = Depends(get_current_user),
) -> dict:
    """Search public literature sources in priority order, retaining the actual source."""
    try:
        return automatic_compatible_search(
            query, operation=operation, preferred_provider=preferred_provider, page=page, limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


class RetentionPolicyIn(BaseModel):
    retention_mode: Literal["temporary", "archive"]
    cache_retention_days: int = Field(default=7, ge=1, le=365)


@router.get("/retention")
def read_retention_policy(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    return data_lifecycle.get_policy(db, user.id)


@router.put("/retention")
def update_retention_policy(
    payload: RetentionPolicyIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    return data_lifecycle.set_policy(
        db, user.id, payload.retention_mode, cache_days=payload.cache_retention_days
    )


@router.post("/records/{provider}/{record_id}", status_code=201)
def retrieve_selected_record(
    provider: str,
    record_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Explicitly retrieve one selected record into the user's chosen retention mode."""
    try:
        return data_lifecycle.retrieve_selected_record(db, user.id, provider, record_id, get_settings())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.get("/artifacts")
def list_selected_artifacts(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[dict]:
    return data_lifecycle.list_artifacts(db, user.id)


@router.get("/artifacts/{artifact_id}/download")
def download_selected_artifact(
    artifact_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> FileResponse:
    path, row = data_lifecycle.artifact_path(db, user.id, artifact_id, get_settings())
    return FileResponse(path, filename=row.file_name, media_type="application/octet-stream")


@router.post("/cleanup")
def cleanup_my_expired_artifacts(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> dict:
    return data_lifecycle.cleanup_expired(db, user_id=user.id, settings=get_settings())


@router.get("/storage")
def storage_usage(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    settings = get_settings()
    total, by_mode, by_owner = data_lifecycle._managed_usage(settings.storage_dir / "scientific-data")
    policy = data_lifecycle.get_policy(db, user.id)
    global_usage = storage_snapshot(settings.storage_dir, database_url=settings.database_url)
    return {
        "user_archive_bytes": by_owner.get(user.id, 0),
        "user_archive_quota_bytes": policy["archive_quota_bytes"],
        "managed_global_bytes": total,
        "managed_by_retention_mode_bytes": by_mode,
        "maximum_managed_bytes": 60 * 1024**3,
        "temporary_quota_bytes": 10 * 1024**3,
        "cached_quota_bytes": 5 * 1024**3,
        "global_storage": global_usage,
    }
