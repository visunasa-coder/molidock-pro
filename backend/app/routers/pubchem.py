from urllib.parse import quote
import time
import math
import re

from app.config import get_settings
from app.services.converter import sdf_to_pdbqt
from app.services.provider_responses import read_limited_text_response, close_provider_response
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
import requests

from app.deps import get_current_user
from app.models import User
from app.services.files import assert_inside_storage, write_managed_text


router = APIRouter(
    prefix="/compound",
    tags=["Compound Search"],
    dependencies=[Depends(get_current_user)],
)
PUBCHEM_BASE_URL = "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound"
MAX_PUBCHEM_SMILES_LENGTH = 4000
MAX_PUBCHEM_CID_DIGITS = 20
MAX_PUBCHEM_MOLECULAR_WEIGHT = 1_000_000
MAX_PUBCHEM_SDF_BYTES = 25 * 1024 * 1024


def _get_provider_response(
    url: str,
    *,
    timeout: int,
    not_found_detail: str,
    stream: bool = False,
) -> requests.Response:
    for attempt in range(3):
        try:
            request_options = {"timeout": timeout}
            if stream:
                request_options["stream"] = True
            response = requests.get(url, **request_options)
        except requests.Timeout as exc:
            if attempt < 2:
                time.sleep(0.1 * (2**attempt))
                continue
            raise HTTPException(status_code=504, detail="PubChem request timed out") from exc
        except requests.ConnectionError as exc:
            if attempt < 2:
                time.sleep(0.1 * (2**attempt))
                continue
            raise HTTPException(status_code=502, detail="PubChem connection failed") from exc
        except requests.RequestException as exc:
            if attempt < 2:
                time.sleep(0.1 * (2**attempt))
                continue
            raise HTTPException(status_code=502, detail="PubChem request failed") from exc

        if response.status_code in {500, 502, 503, 504} and attempt < 2:
            close_provider_response(response)
            time.sleep(0.1 * (2**attempt))
            continue
        if response.status_code == 404:
            close_provider_response(response)
            raise HTTPException(status_code=404, detail=not_found_detail)
        if response.status_code == 429:
            close_provider_response(response)
            raise HTTPException(status_code=429, detail="PubChem rate limit reached")
        if response.status_code != 200:
            close_provider_response(response)
            raise HTTPException(status_code=502, detail="PubChem returned an error")
        return response

    raise HTTPException(status_code=502, detail="PubChem request failed")


def _validate_cid(cid: int) -> int:
    if cid <= 0:
        raise HTTPException(status_code=400, detail="PubChem CID must be a positive integer")
    return cid


def _validate_property_record(properties: object, *, expected_cid: int | None = None) -> dict:
    if not isinstance(properties, list) or not properties or not isinstance(properties[0], dict):
        raise HTTPException(status_code=502, detail="PubChem returned an invalid property response")

    props = properties[0]
    string_limits = {
        "IUPACName": 1000,
        "MolecularFormula": 200,
        "CanonicalSMILES": MAX_PUBCHEM_SMILES_LENGTH,
        "ConnectivitySMILES": MAX_PUBCHEM_SMILES_LENGTH,
        "SMILES": MAX_PUBCHEM_SMILES_LENGTH,
        "IsomericSMILES": MAX_PUBCHEM_SMILES_LENGTH,
    }
    for field, maximum in string_limits.items():
        value = props.get(field)
        if value is not None and (
            not isinstance(value, str)
            or not value.strip()
            or len(value) > maximum
        ):
            raise HTTPException(status_code=502, detail="PubChem returned an invalid property response")

    molecular_weight = props.get("MolecularWeight")
    if molecular_weight is not None:
        if isinstance(molecular_weight, bool) or not isinstance(molecular_weight, (int, float, str)):
            raise HTTPException(status_code=502, detail="PubChem returned an invalid property response")
        if isinstance(molecular_weight, str) and not molecular_weight.strip():
            raise HTTPException(status_code=502, detail="PubChem returned an invalid property response")
        try:
            molecular_weight = float(molecular_weight.strip() if isinstance(molecular_weight, str) else molecular_weight)
        except (ValueError, OverflowError):
            raise HTTPException(status_code=502, detail="PubChem returned an invalid property response") from None
        if (
            not math.isfinite(molecular_weight)
            or molecular_weight <= 0
            or molecular_weight > MAX_PUBCHEM_MOLECULAR_WEIGHT
        ):
            raise HTTPException(status_code=502, detail="PubChem returned an invalid property response")

    returned_cid = props.get("CID")
    if returned_cid is not None:
        if isinstance(returned_cid, bool) or not (
            isinstance(returned_cid, int)
            or isinstance(returned_cid, str) and re.fullmatch(r"[0-9]+", returned_cid)
        ):
            raise HTTPException(status_code=502, detail="PubChem returned an invalid property response")
        if len(str(returned_cid)) > MAX_PUBCHEM_CID_DIGITS or int(returned_cid) <= 0:
            raise HTTPException(status_code=502, detail="PubChem returned an invalid property response")
        if expected_cid is not None and int(returned_cid) != expected_cid:
            raise HTTPException(status_code=502, detail="PubChem returned a mismatched compound identifier")

    validated = dict(props)
    if molecular_weight is not None:
        validated["MolecularWeight"] = molecular_weight
    for field in string_limits:
        if isinstance(validated.get(field), str):
            validated[field] = validated[field].strip()
    if not any(validated.get(field) for field in ("SMILES", "IsomericSMILES", "CanonicalSMILES", "ConnectivitySMILES")):
        raise HTTPException(status_code=502, detail="PubChem returned unsupported chemical identity data")
    return validated


@router.get("/search")
def search_compound(name: str = Query(..., min_length=1, max_length=200)) -> dict:
    query = name.strip()
    if not query:
        raise HTTPException(status_code=400, detail="Compound name cannot be blank")

    cid_url = f"{PUBCHEM_BASE_URL}/name/{quote(query, safe='')}/cids/JSON"
    cid_response = _get_provider_response(
        cid_url,
        timeout=15,
        not_found_detail="Compound not found in PubChem",
    )
    try:
        cid_payload = cid_response.json()
        cids = cid_payload.get("IdentifierList", {}).get("CID", [])
        raw_cid = cids[0] if isinstance(cids, list) and cids else None
        if raw_cid is None:
            raise HTTPException(status_code=404, detail="No compound identifier found in PubChem")
        if isinstance(raw_cid, bool) or not (
            isinstance(raw_cid, int)
            or isinstance(raw_cid, str) and re.fullmatch(r"[0-9]+", raw_cid)
        ):
            raise ValueError("Invalid CID")
        if len(str(raw_cid)) > MAX_PUBCHEM_CID_DIGITS:
            raise ValueError("Invalid CID")
        cid = int(raw_cid)
        if cid <= 0:
            raise ValueError("Invalid CID")
    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        raise HTTPException(status_code=502, detail="PubChem returned an invalid compound identifier response") from exc
    prop_url = (
        f"{PUBCHEM_BASE_URL}/cid/{cid}/property/"
        "MolecularFormula,MolecularWeight,SMILES,ConnectivitySMILES,IUPACName/JSON"
    )
    prop_response = _get_provider_response(
        prop_url,
        timeout=15,
        not_found_detail="PubChem properties were not found for this compound",
    )
    try:
        property_payload = prop_response.json()
        props = _validate_property_record(
            property_payload.get("PropertyTable", {}).get("Properties", []), expected_cid=cid
        )
    except HTTPException:
        raise
    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        raise HTTPException(status_code=502, detail="PubChem returned an invalid property response") from exc

    isomeric_field = next((field for field in ("SMILES", "IsomericSMILES") if props.get(field)), None)
    connectivity_field = next((field for field in ("ConnectivitySMILES", "CanonicalSMILES") if props.get(field)), None)
    selected_field = isomeric_field or connectivity_field
    selected_smiles = props.get(selected_field) if selected_field else None

    return {
        "query": query,
        "cid": cid,
        "iupac_name": props.get("IUPACName"),
        "molecular_formula": props.get("MolecularFormula"),
        "molecular_weight": props.get("MolecularWeight"),
        # Legacy name is retained for existing consumers. The source-field metadata
        # makes clear when only connectivity (no stereochemistry) was available.
        "canonical_smiles": selected_smiles,
        "isomeric_smiles": props.get(isomeric_field) if isomeric_field else None,
        "connectivity_smiles": props.get(connectivity_field) if connectivity_field else None,
        "smiles_source_field": selected_field,
        "smiles_representation": "stereochemical" if isomeric_field else "connectivity_only",
        "stereochemistry_available": bool(isomeric_field),
        "source": "PubChem",
        "source_url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}",
    }


@router.get("/download-sdf/{cid}")
def download_sdf(cid: int, user: User = Depends(get_current_user)) -> dict:
    cid = _validate_cid(cid)
    sdf_url = f"{PUBCHEM_BASE_URL}/cid/{cid}/SDF?record_type=3d"
    response = _get_provider_response(
        sdf_url,
        timeout=30,
        not_found_detail="3D SDF not available for this compound",
        stream=True,
    )
    sdf_text = read_limited_text_response(response, max_bytes=MAX_PUBCHEM_SDF_BYTES, provider="PubChem")
    if not sdf_text.strip() or "$$$$" not in sdf_text.splitlines():
        raise HTTPException(status_code=502, detail="PubChem returned an invalid SDF response")

    settings = get_settings()
    storage_dir = settings.storage_dir / "users" / str(user.id) / "compounds"
    storage_dir.mkdir(parents=True, exist_ok=True)
    file_path = storage_dir / f"compound_{cid}.sdf"
    write_managed_text(file_path, sdf_text, owner_id=user.id, purpose="retrieved-pubchem-structure", settings=settings)

    return {
        "cid": cid,
        "message": "SDF downloaded successfully",
        "file_url": f"/compound/files/{cid}/sdf",
        "source": "PubChem",
        "source_url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}",
    }


@router.get("/convert-pdbqt/{cid}")
def convert_compound_to_pdbqt(cid: int, user: User = Depends(get_current_user)) -> dict:
    cid = _validate_cid(cid)
    storage_dir = get_settings().storage_dir / "users" / str(user.id) / "compounds"
    sdf_path = storage_dir / f"compound_{cid}.sdf"
    if not sdf_path.is_file():
        raise HTTPException(status_code=404, detail="Download the PubChem SDF before conversion")

    try:
        pdbqt_path = sdf_to_pdbqt(str(sdf_path))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The PubChem structure could not be converted to a valid PDBQT ligand",
        ) from exc

    return {
        "cid": cid,
        "message": "PDBQT converted successfully",
        "file_url": f"/compound/files/{cid}/pdbqt",
        "source": "PubChem",
        "source_url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}",
    }


@router.get("/files/{cid}/{kind}")
def get_compound_file(
    cid: int,
    kind: str,
    user: User = Depends(get_current_user),
) -> FileResponse:
    cid = _validate_cid(cid)
    if kind not in {"sdf", "pdbqt"}:
        raise HTTPException(status_code=404, detail="Compound file not found")
    path = get_settings().storage_dir / "users" / str(user.id) / "compounds" / f"compound_{cid}.{kind}"
    resolved = assert_inside_storage(path)
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="Compound file not found")
    return FileResponse(resolved, media_type="chemical/x-mdl-sdfile" if kind == "sdf" else "text/plain")
