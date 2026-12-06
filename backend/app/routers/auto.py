import hashlib
from pathlib import Path
import re
import shutil
from urllib.parse import quote
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
import requests
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import get_current_user
from app.models import DockingJob, User
from app.schemas import BoxParams, DockingJobOut
from app.services.converter import sdf_to_pdbqt, pdb_to_pdbqt
from app.services.docking import derive_vina_seed, execute_docking_job
from app.services.grid import predict_grid_from_pdb
from app.services.subscriptions import check_can_start_job, ensure_can_start_job
from app.routers.docking import serialize_job


router = APIRouter(prefix="/auto", tags=["Auto Workflow"])


@router.get("/test")
def auto_test():
    return {
        "message": "Auto workflow route is working"
    }


@router.post("/prepare")
def auto_prepare(
    protein: str = Query(..., min_length=2, max_length=200),
    compound: str = Query(..., min_length=2, max_length=200),
    user: User = Depends(get_current_user),
):
    prepared = _prepare_auto_inputs(protein=protein, compound=compound)
    return {
        "message": prepared["message"],
        "compound": {
            "query": prepared["compound"]["query"],
            "cid": prepared["compound"]["cid"],
            "source": prepared["compound"]["source"],
        },
        "protein": {
            "query": prepared["protein"]["query"],
            "pdb_id": prepared["protein"]["pdb_id"],
            "source": prepared["protein"]["source"],
        },
        "grid": prepared["grid"],
    }


def _prepare_auto_inputs(protein: str, compound: str):
    if not isinstance(protein, str) or not isinstance(compound, str):
        raise HTTPException(status_code=400, detail="Protein and compound queries must be text.")
    protein = protein.strip()
    compound = compound.strip()
    if not 2 <= len(protein) <= 200 or not 2 <= len(compound) <= 200:
        raise HTTPException(status_code=400, detail="Protein and compound queries must be 2 to 200 characters.")

    settings = get_settings()
    # Provider records are shared across users, but generated files must not be:
    # concurrent preparations for the same CID/PDB ID otherwise overwrite one another.
    workspace = settings.storage_dir / "auto-prep" / str(uuid.uuid4())
    try:
        workspace.mkdir(parents=True, exist_ok=False)

        cid_url = (
            "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/"
            f"{quote(compound, safe='')}/cids/JSON"
        )

        cid_response = requests.get(cid_url, timeout=20)
        cid_response.raise_for_status()

        cid_value = cid_response.json()["IdentifierList"]["CID"][0]
        if isinstance(cid_value, bool):
            raise ValueError("Invalid PubChem CID")
        cid = int(cid_value)
        if cid <= 0:
            raise ValueError("Invalid PubChem CID")

        sdf_url = (
            "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/"
            f"{cid}/SDF?record_type=3d"
        )

        sdf_response = requests.get(sdf_url, timeout=30)

        if sdf_response.status_code == 404:
            raise HTTPException(status_code=404, detail="3D SDF not available")
        if sdf_response.status_code != 200:
            raise HTTPException(status_code=502, detail="PubChem structure request failed")
        if not sdf_response.text.strip() or "$$$$" not in sdf_response.text.splitlines():
            raise ValueError("Invalid SDF response")

        sdf_path = workspace / f"compound_{cid}.sdf"

        with open(sdf_path, "w", encoding="utf-8") as f:
            f.write(sdf_response.text)

        ligand_pdbqt = sdf_to_pdbqt(str(sdf_path))

        pdb_query = {
            "query": {
                "type": "terminal",
                "service": "full_text",
                "parameters": {
                    "value": protein,
                },
            },
            "return_type": "entry",
            "request_options": {
                "paginate": {
                    "start": 0,
                    "rows": 1,
                }
            },
        }

        pdb_search = requests.post(
            "https://search.rcsb.org/rcsbsearch/v2/query",
            json=pdb_query,
            timeout=20,
        )

        pdb_search.raise_for_status()

        result_set = pdb_search.json().get("result_set", [])

        if not result_set:
            raise HTTPException(status_code=404, detail="No PDB found for protein")

        pdb_id = str(result_set[0]["identifier"]).upper()
        if not re.fullmatch(r"[0-9][A-Z0-9]{3}", pdb_id):
            raise ValueError("Invalid RCSB PDB identifier")

        pdb_url = f"https://files.rcsb.org/download/{pdb_id}.pdb"
        pdb_response = requests.get(pdb_url, timeout=30)

        if pdb_response.status_code == 404:
            raise HTTPException(status_code=404, detail="PDB download failed")
        if pdb_response.status_code != 200:
            raise HTTPException(status_code=502, detail="RCSB PDB download failed")
        if not any(line.startswith(("ATOM  ", "HETATM")) for line in pdb_response.text.splitlines()):
            raise ValueError("Invalid PDB response")

        pdb_path = workspace / f"{pdb_id}.pdb"

        with open(pdb_path, "w", encoding="utf-8") as f:
            f.write(pdb_response.text)

        receptor_pdbqt = pdb_to_pdbqt(str(pdb_path))

        grid = predict_grid_from_pdb(pdb_path)

        return {
            "message": "Auto preparation completed successfully",
            "compound": {
                "query": compound,
                "cid": cid,
                "source": "PubChem PUG REST",
                "sdf_path": str(sdf_path),
                "ligand_pdbqt": ligand_pdbqt,
            },
            "protein": {
                "query": protein,
                "pdb_id": pdb_id,
                "source": "RCSB PDB Search and File Services",
                "pdb_path": str(pdb_path),
                "receptor_pdbqt": receptor_pdbqt,
            },
            "workspace": str(workspace),
            "grid": grid,
        }

    except HTTPException:
        shutil.rmtree(workspace, ignore_errors=True)
        raise

    except requests.RequestException:
        shutil.rmtree(workspace, ignore_errors=True)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="An external compound or protein provider request failed.",
        ) from None
    except (ValueError, KeyError, TypeError, IndexError):
        shutil.rmtree(workspace, ignore_errors=True)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="An external compound or protein provider returned an invalid response.",
        ) from None
    except Exception:
        shutil.rmtree(workspace, ignore_errors=True)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Automated preparation failed; verify the structures and scientific-tool configuration.",
        ) from None


@router.post("/dock", response_model=DockingJobOut, status_code=status.HTTP_202_ACCEPTED)
def auto_dock(
    background_tasks: BackgroundTasks,
    protein: str = Query(..., min_length=2, max_length=200),
    compound: str = Query(..., min_length=2, max_length=200),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    check_can_start_job(db, user)
    db.rollback()
    prepared = _prepare_auto_inputs(protein=protein, compound=compound)

    settings = get_settings()
    grid = prepared["grid"]

    box = BoxParams(
        center_x=grid["center_x"],
        center_y=grid["center_y"],
        center_z=grid["center_z"],
        size_x=grid["size_x"],
        size_y=grid["size_y"],
        size_z=grid["size_z"],
        exhaustiveness=16,
        num_modes=10,
    )

    ensure_can_start_job(db, user)

    protein_path = Path(prepared["protein"]["receptor_pdbqt"])
    ligand_path = Path(prepared["compound"]["ligand_pdbqt"])
    job_id = str(uuid.uuid4())
    input_payload = {
        "protein_path": str(protein_path),
        "protein_sha256": hashlib.sha256(protein_path.read_bytes()).hexdigest(),
        "ligand_path": str(ligand_path),
        "ligand_sha256": hashlib.sha256(ligand_path.read_bytes()).hexdigest(),
        "box": box.model_dump(),
        "cpu": settings.max_parallel_cpu,
    }
    input_payload["seed"] = derive_vina_seed(job_id, input_payload)
    job = DockingJob(
        id=job_id,
        user_id=user.id,
        protein_name=prepared["protein"]["pdb_id"],
        ligand_name=compound,
        work_dir=str(settings.storage_dir / "jobs" / job_id),
        input_json=input_payload,
    )

    db.add(job)
    db.commit()
    db.refresh(job)

    background_tasks.add_task(execute_docking_job, job.id)

    return serialize_job(job)
