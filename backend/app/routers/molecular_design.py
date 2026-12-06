from fastapi import APIRouter, Depends
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.services.molecular_design import analyze_molecule, minimize_molecule


router = APIRouter(prefix="/design", tags=["molecular-design"])


class MolecularDesignRequest(BaseModel):
    smiles: str = Field(min_length=1, max_length=4000)
    conformer_count: int = Field(default=3, ge=0, le=8)
    seed: int = Field(default=20261124, ge=1, le=2_147_483_647)


class MolecularMechanicsRequest(BaseModel):
    smiles: str = Field(min_length=1, max_length=4000)
    force_field: Literal["MMFF94", "MMFF94s", "UFF"] = "MMFF94"
    seed: int = Field(default=20261124, ge=1, le=2_147_483_647)
    max_iterations: int = Field(default=200, ge=1, le=300)


@router.post("/analyze")
def molecular_design_analysis(
    payload: MolecularDesignRequest,
    _user: User = Depends(get_current_user),
) -> dict:
    return analyze_molecule(payload.smiles, conformer_count=payload.conformer_count, seed=payload.seed)


@router.post("/minimize")
def molecular_mechanics_minimization(
    payload: MolecularMechanicsRequest,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict:
    return minimize_molecule(
        payload.smiles,
        force_field_name=payload.force_field,
        seed=payload.seed,
        max_iterations=payload.max_iterations,
        db=db,
    )
