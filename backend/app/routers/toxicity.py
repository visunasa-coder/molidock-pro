from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.deps import get_current_user
from app.models import User
from app.services.toxicity import predict_toxicity

router = APIRouter(
    prefix="/toxicity",
    tags=["Toxicity"]
)


class ToxicityRequest(BaseModel):
    smiles: str = Field(min_length=1, max_length=4000)


@router.post("/predict")
def toxicity_predict(request: ToxicityRequest, user: User = Depends(get_current_user)):
    return predict_toxicity(request.smiles.strip())
