from fastapi import APIRouter, Depends

from app.config import get_settings
from app.deps import require_platform_admin
from app.models import User
from app.services.engine_registry import get_engine_registry
from app.services.rdkit_diagnostics import probe_rdkit_capabilities

router = APIRouter(prefix="/engines", tags=["scientific infrastructure"])


@router.get("")
def engine_registry(_user: User = Depends(require_platform_admin)) -> dict:
    result = get_engine_registry(get_settings())
    result["chemistry_runtime"] = probe_rdkit_capabilities()
    return result
