from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.services import qsar


router = APIRouter(prefix="/qsar", tags=["SAR and QSAR"])


class QSARRecordIn(BaseModel):
    smiles: str = Field(min_length=1, max_length=4000)
    value: float
    unit: Literal["M", "mM", "uM", "nM", "pActivity"]


class QSARFitIn(BaseModel):
    name: str = Field(default="", max_length=160)
    endpoint: Literal["IC50", "Ki", "Kd", "EC50"]
    records: list[QSARRecordIn] = Field(min_length=12, max_length=1000)
    dataset_source: str = Field(default="user supplied", max_length=200)
    source_license: str = Field(default="not specified by researcher", max_length=120)


class QSARPredictionIn(BaseModel):
    smiles: list[str] = Field(min_length=1, max_length=100)


@router.post("/models", status_code=201)
def fit_model(payload: QSARFitIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    return qsar.fit_qsar_model(
        db, user.id, name=payload.name, endpoint=payload.endpoint,
        records=[item.model_dump() for item in payload.records],
        dataset_source=payload.dataset_source, source_license=payload.source_license,
    )


@router.get("/models")
def list_models(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[dict]:
    return qsar.list_qsar_models(db, user.id)


@router.post("/models/{model_id}/predict")
def predict(model_id: str, payload: QSARPredictionIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    return qsar.predict_qsar(db, user.id, model_id, payload.smiles)


@router.delete("/models/{model_id}", status_code=204)
def remove_model(model_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> None:
    if not qsar.delete_qsar_model(db, user.id, model_id):
        raise HTTPException(status_code=404, detail="QSAR model not found.")
