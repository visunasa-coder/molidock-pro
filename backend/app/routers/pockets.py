from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.deps import get_current_user
from app.models import User
from app.services.pockets import PocketInputError, detect_pocket_candidates


router = APIRouter(prefix="/pockets", tags=["binding-site candidates"])


class PocketDetectionRequest(BaseModel):
    structure_text: str = Field(min_length=1, max_length=4_000_000)
    grid_spacing_angstrom: float = Field(default=2.5, ge=1.5, le=4.0)
    candidate_limit: int = Field(default=5, ge=1, le=8)
    min_separation_angstrom: float = Field(default=6.0, ge=4.0, le=12.0)


@router.post("/detect")
def detect_pockets(
    payload: PocketDetectionRequest,
    _user: User = Depends(get_current_user),
) -> dict:
    try:
        return detect_pocket_candidates(
            payload.structure_text,
            grid_spacing=payload.grid_spacing_angstrom,
            max_candidates=payload.candidate_limit,
            min_separation=payload.min_separation_angstrom,
        )
    except PocketInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
