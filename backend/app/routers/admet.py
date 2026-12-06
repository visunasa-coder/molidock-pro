from fastapi import APIRouter, Depends, Form, HTTPException, Query, status
import requests
from urllib.parse import quote

from app.deps import get_current_user
from app.models import User
from app.schemas import ADMETPrediction
from app.services.admet import MAX_SMILES_LENGTH, predict_admet


router = APIRouter(prefix="/admet", tags=["admet"])


@router.post("", response_model=ADMETPrediction)
def admet(
    smiles: str = Form(..., min_length=1, max_length=MAX_SMILES_LENGTH),
    user: User = Depends(get_current_user),
) -> ADMETPrediction:
    return predict_admet(smiles.strip())


@router.get("/compound", response_model=ADMETPrediction)
def admet_by_compound_name(
    name: str = Query(..., min_length=1, max_length=200),
    user: User = Depends(get_current_user),
):
    try:
        compound_name = name.strip()
        if not compound_name:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Compound name is required")
        encoded_name = quote(compound_name, safe="")
        cid_url = (
            "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/"
            f"{encoded_name}/cids/JSON"
        )

        cid_response = requests.get(cid_url, timeout=20)
        if cid_response.status_code == 404:
            raise HTTPException(status_code=404, detail="Compound was not found in PubChem")
        cid_response.raise_for_status()

        cid_list = cid_response.json().get("IdentifierList", {}).get("CID", [])
        if not cid_list:
            raise HTTPException(status_code=404, detail="PubChem returned no compound identifier")
        raw_cid = cid_list[0]
        if isinstance(raw_cid, bool) or not (
            isinstance(raw_cid, int)
            or isinstance(raw_cid, str) and raw_cid.isdigit()
        ):
            raise HTTPException(status_code=502, detail="PubChem returned an invalid compound identifier")
        if len(str(raw_cid)) > 20 or int(raw_cid) <= 0:
            raise HTTPException(status_code=502, detail="PubChem returned an invalid compound identifier")
        cid = int(raw_cid)

        prop_url = (
            "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/"
            f"{cid}/property/SMILES,ConnectivitySMILES/JSON"
        )

        prop_response = requests.get(prop_url, timeout=20)
        if prop_response.status_code == 404:
            raise HTTPException(status_code=404, detail="Compound properties were not found in PubChem")
        prop_response.raise_for_status()

        props_list = prop_response.json().get("PropertyTable", {}).get("Properties", [])
        if not props_list:
            raise HTTPException(status_code=502, detail="PubChem returned no compound properties")
        props = props_list[0]

        property_cid = props.get("CID")
        if property_cid is not None and (
            isinstance(property_cid, bool)
            or not str(property_cid).isdigit()
            or int(property_cid) != int(cid)
        ):
            raise HTTPException(status_code=502, detail="PubChem returned a mismatched compound identifier")

        smiles_fields = ("SMILES", "IsomericSMILES", "ConnectivitySMILES", "CanonicalSMILES")
        for field in smiles_fields:
            value = props.get(field)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise HTTPException(status_code=502, detail="PubChem did not return a usable SMILES structure")
            if isinstance(value, str) and len(value) > MAX_SMILES_LENGTH:
                raise HTTPException(
                    status_code=422,
                    detail=f"PubChem compound structure exceeds the {MAX_SMILES_LENGTH}-character limit",
                )
        smiles = next((props.get(field) for field in smiles_fields if props.get(field)), None)

        if not isinstance(smiles, str) or not smiles.strip():
            raise HTTPException(status_code=502, detail="PubChem did not return a usable SMILES structure")
        if len(smiles) > MAX_SMILES_LENGTH:
            raise HTTPException(
                status_code=422,
                detail=f"PubChem compound structure exceeds the {MAX_SMILES_LENGTH}-character limit",
            )

        return predict_admet(smiles.strip())

    except HTTPException:
        raise
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail="PubChem request failed") from exc
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="PubChem returned an unexpected response") from exc
