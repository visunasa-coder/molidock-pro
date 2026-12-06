from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.services.scientific_job_queue import cancel_scientific_job, enqueue_scientific_job, get_scientific_job
from app.services.rdkit_diagnostics import require_rdkit_capabilities


router = APIRouter(prefix="/scientific-jobs", tags=["scientific execution"])


class MMJobIn(BaseModel):
    smiles: str = Field(min_length=1, max_length=4000)
    force_field: Literal["MMFF94", "MMFF94s", "UFF"] = "MMFF94"
    seed: int = Field(default=20261124, ge=1, le=2_147_483_647)
    max_iterations: int = Field(default=200, ge=1, le=300)
    priority: int = Field(default=0, ge=0, le=5)


class QSARJobRecordIn(BaseModel):
    smiles: str = Field(min_length=1, max_length=4000)
    value: float
    unit: Literal["M", "mM", "uM", "nM", "pActivity"]


class QSARJobIn(BaseModel):
    name: str = Field(default="", max_length=160)
    endpoint: Literal["IC50", "Ki", "Kd", "EC50"]
    records: list[QSARJobRecordIn] = Field(min_length=12, max_length=1000)
    dataset_source: str = Field(default="user supplied", max_length=200)
    source_license: str = Field(default="not specified by researcher", max_length=120)
    priority: int = Field(default=0, ge=0, le=5)


@router.post("/molecular-mechanics", status_code=status.HTTP_202_ACCEPTED)
def submit_mm_job(payload: MMJobIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    require_rdkit_capabilities("conformer_generation_forcefield")
    job = enqueue_scientific_job(db, user.id, "mm_minimize", payload.model_dump())
    job["status_url"] = f"/scientific-jobs/{job['id']}"
    return job


@router.post("/qsar", status_code=status.HTTP_202_ACCEPTED)
def submit_qsar_job(payload: QSARJobIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    require_rdkit_capabilities("fingerprints_similarity", "molecular_descriptors_lipinski", requires_numpy=True)
    job = enqueue_scientific_job(db, user.id, "qsar_fit", payload.model_dump())
    job["status_url"] = f"/scientific-jobs/{job['id']}"
    return job


@router.get("/{job_id}")
def read_scientific_job(job_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    return get_scientific_job(db, user.id, job_id)


@router.delete("/{job_id}")
def request_scientific_job_cancellation(
    job_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    return cancel_scientific_job(db, user.id, job_id)
