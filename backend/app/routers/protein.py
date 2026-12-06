from collections.abc import Mapping
import math
import re

from app.config import get_settings
from app.services.grid import predict_grid_from_pdb
from app.services.converter import pdb_to_pdbqt
from app.services.provider_responses import read_limited_text_response, close_provider_response
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
import requests

from app.deps import get_current_user
from app.models import User
from app.services.files import assert_inside_storage, write_managed_text

router = APIRouter(
    prefix="/protein",
    tags=["Protein Search"],
    dependencies=[Depends(get_current_user)],
)
PDB_ID_PATTERN = re.compile(r"^[0-9][A-Z0-9]{3}$")
MAX_RCSB_SEARCH_RESULTS = 10
MAX_RCSB_PDB_BYTES = 100 * 1024 * 1024


@router.get("/search")
def search_protein(name: str = Query(..., min_length=2, max_length=200)):
    query = {
        "query": {
            "type": "terminal",
            "service": "full_text",
            "parameters": {
                "value": name
            }
        },
        "return_type": "entry",
        "request_options": {
            "paginate": {
                "start": 0,
                "rows": 10
            }
        }
    }

    try:
        response = requests.post(
            "https://search.rcsb.org/rcsbsearch/v2/query",
            json=query,
            timeout=20,
        )
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail="RCSB PDB search request failed") from exc

    if response.status_code == 404:
        raise HTTPException(status_code=404, detail="No matching PDB entries were found")
    if response.status_code != 200:
        raise HTTPException(
            status_code=502,
            detail="RCSB PDB search returned an error",
        )

    try:
        payload = response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="RCSB PDB returned an invalid response") from exc

    if not isinstance(payload, Mapping) or not isinstance(payload.get("result_set"), list):
        raise HTTPException(status_code=502, detail="RCSB PDB returned an invalid search response")
    results = payload["result_set"]
    if len(results) > MAX_RCSB_SEARCH_RESULTS:
        raise HTTPException(status_code=502, detail="RCSB PDB returned an invalid search response")
    for result in results:
        if not isinstance(result, Mapping):
            raise HTTPException(status_code=502, detail="RCSB PDB returned an invalid search response")
        identifier = result.get("identifier")
        score = result.get("score")
        if not isinstance(identifier, str) or not PDB_ID_PATTERN.fullmatch(identifier.upper()):
            raise HTTPException(status_code=502, detail="RCSB PDB returned an invalid search response")
        if score is not None and (
            isinstance(score, bool)
            or not isinstance(score, (int, float))
            or isinstance(score, float) and not math.isfinite(score)
        ):
            raise HTTPException(status_code=502, detail="RCSB PDB returned an invalid search response")
    return payload


@router.get("/download/{pdb_id}")
def download_pdb(pdb_id: str, user: User = Depends(get_current_user)):
    pdb_id = _validate_pdb_id(pdb_id)

    url = f"https://files.rcsb.org/download/{pdb_id}.pdb"
    try:
        response = requests.get(url, timeout=30, stream=True)
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail="RCSB PDB download request failed") from exc

    if response.status_code == 404:
        close_provider_response(response)
        raise HTTPException(status_code=404, detail="PDB file not found")
    if response.status_code != 200:
        close_provider_response(response)
        raise HTTPException(status_code=502, detail="RCSB PDB download returned an error")
    pdb_text = read_limited_text_response(response, max_bytes=MAX_RCSB_PDB_BYTES, provider="RCSB PDB")
    if not any(line.startswith(("ATOM  ", "HETATM")) for line in pdb_text.splitlines()):
        raise HTTPException(status_code=502, detail="RCSB PDB response contained no atom records")

    settings = get_settings()
    settings.storage_dir.mkdir(parents=True, exist_ok=True)
    storage_dir = settings.storage_dir / "users" / str(user.id) / "proteins"
    storage_dir.mkdir(parents=True, exist_ok=True)
    file_path = storage_dir / f"{pdb_id}.pdb"

    write_managed_text(file_path, pdb_text, owner_id=user.id, purpose="retrieved-protein-structure", settings=settings)

    return {
        "pdb_id": pdb_id,
        "message": "PDB downloaded successfully",
        "file_url": f"/protein/files/{pdb_id}/pdb",
    }

@router.get("/prepare/{pdb_id}")
def prepare_protein(pdb_id: str, user: User = Depends(get_current_user)):
    pdb_id = _validate_pdb_id(pdb_id)
    storage_dir = get_settings().storage_dir / "users" / str(user.id) / "proteins"
    pdb_path = storage_dir / f"{pdb_id}.pdb"
    if not pdb_path.is_file():
        raise HTTPException(status_code=404, detail="Download the PDB structure before preparation")

    try:
        pdbqt_path = pdb_to_pdbqt(pdb_path)
    except Exception as exc:
        raise HTTPException(status_code=422, detail="The PDB structure could not be prepared as a valid receptor") from exc

    return {
        "pdb_id": pdb_id,
        "message": "Protein prepared successfully",
        "file_url": f"/protein/files/{pdb_id}/pdbqt",
    }

@router.get("/grid/{pdb_id}")
def predict_grid(pdb_id: str, user: User = Depends(get_current_user)):
    pdb_id = _validate_pdb_id(pdb_id)
    storage_dir = get_settings().storage_dir / "users" / str(user.id) / "proteins"
    pdb_path = storage_dir / f"{pdb_id}.pdb"
    if not pdb_path.is_file():
        raise HTTPException(status_code=404, detail="Download the PDB structure before predicting its grid")

    try:
        grid = predict_grid_from_pdb(pdb_path)
    except Exception as exc:
        raise HTTPException(status_code=422, detail="PDB atom coordinates could not define a docking grid") from exc

    return {
        "pdb_id": pdb_id,
        "message": "Grid predicted successfully",
        "grid": grid
    }


@router.get("/files/{pdb_id}/{kind}")
def get_protein_file(
    pdb_id: str,
    kind: str,
    user: User = Depends(get_current_user),
) -> FileResponse:
    pdb_id = _validate_pdb_id(pdb_id)
    if kind not in {"pdb", "pdbqt"}:
        raise HTTPException(status_code=404, detail="Protein file not found")
    path = get_settings().storage_dir / "users" / str(user.id) / "proteins" / f"{pdb_id}.{kind}"
    resolved = assert_inside_storage(path)
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="Protein file not found")
    return FileResponse(resolved, media_type="chemical/x-pdb" if kind == "pdb" else "text/plain")


def _validate_pdb_id(value: str) -> str:
    pdb_id = value.strip().upper()
    if not PDB_ID_PATTERN.fullmatch(pdb_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="PDB ID must be a four-character identifier such as 1ABC.",
        )
    return pdb_id
