"""Bounded orchestration across geometric pocket candidates."""

import json
import shutil
import uuid
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import get_current_user
from app.models import DockingJob, JobStatus, User
from app.schemas import BoxParams
from app.services.docking import derive_vina_seed, execute_docking_job
from app.services.files import ALLOWED_LIGAND_EXTENSIONS, ALLOWED_PROTEIN_EXTENSIONS, persist_upload
from app.services.subscriptions import check_can_start_jobs, ensure_can_start_jobs

router = APIRouter(prefix="/dock", tags=["docking"])
MAX_BLIND_POCKETS = 5


def _validate_boxes(raw: str, *, exhaustiveness: int, num_modes: int) -> list[dict]:
    try:
        values = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail="pocket_boxes must be a JSON array of candidate box objects") from exc
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_BLIND_POCKETS:
        raise HTTPException(status_code=422, detail=f"Supply between 1 and {MAX_BLIND_POCKETS} pocket boxes per blind-docking group")
    boxes = []
    seen = set()
    for index, value in enumerate(values, start=1):
        if not isinstance(value, dict):
            raise HTTPException(status_code=422, detail=f"Pocket box {index} must be an object")
        payload = dict(value)
        payload.update(exhaustiveness=exhaustiveness, num_modes=num_modes)
        try:
            box = BoxParams.model_validate(payload)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=f"Pocket box {index} is invalid: {exc.errors()[0]['msg']}") from exc
        signature = tuple(round(getattr(box, name), 3) for name in (
            "center_x", "center_y", "center_z", "size_x", "size_y", "size_z"
        ))
        if signature in seen:
            raise HTTPException(status_code=422, detail=f"Pocket box {index} duplicates another candidate")
        seen.add(signature)
        boxes.append(box.model_dump())
    return boxes


@router.post("/blind", status_code=status.HTTP_202_ACCEPTED)
async def create_blind_docking_jobs(
    background_tasks: BackgroundTasks,
    protein_file: UploadFile = File(...),
    ligand_file: UploadFile = File(...),
    pocket_boxes: str = Form(...),
    protein_name: str = Form("Protein"),
    ligand_name: str = Form("Ligand"),
    exhaustiveness: int = Form(8, ge=1, le=32),
    num_modes: int = Form(5, ge=1, le=10),
    seed: int | None = Form(None, ge=1, le=2_147_483_647),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    boxes = _validate_boxes(pocket_boxes, exhaustiveness=exhaustiveness, num_modes=num_modes)
    if Path(protein_file.filename or "").suffix.lower() != ".pdbqt":
        raise HTTPException(status_code=400, detail="Blind docking requires a prepared receptor in PDBQT format")
    if Path(ligand_file.filename or "").suffix.lower() != ".pdbqt":
        raise HTTPException(status_code=400, detail="Blind docking requires a prepared ligand in PDBQT format")

    count = len(boxes)
    check_can_start_jobs(db, user, requested_jobs=count)
    db.rollback()

    settings = get_settings()
    batch_id = str(uuid.uuid4())
    group_dir = settings.storage_dir / "users" / str(user.id) / "blind-docking" / batch_id
    created = False
    try:
        group_dir.mkdir(parents=True, exist_ok=False)
        created = True
        protein = await persist_upload(protein_file, group_dir / "protein", ALLOWED_PROTEIN_EXTENSIONS)
        ligand = await persist_upload(
            ligand_file,
            group_dir / "ligand",
            ALLOWED_LIGAND_EXTENSIONS,
            max_bytes=settings.upload_limit_bytes - protein.size_bytes,
        )

        jobs = []
        for index, box in enumerate(boxes, start=1):
            job_id = str(uuid.uuid4())
            payload = {
                "protein_path": str(protein.path),
                "protein_sha256": protein.sha256,
                "ligand_path": str(ligand.path),
                "ligand_sha256": ligand.sha256,
                "box": box,
                "cpu": settings.max_parallel_cpu,
                "batch_id": batch_id,
                "batch_index": index,
                "batch_size": count,
                "blind_docking": {
                    "method": "user-selected geometric pocket candidate box",
                    "candidate_rank": index,
                    "candidate_box": {key: box[key] for key in (
                        "center_x", "center_y", "center_z", "size_x", "size_y", "size_z"
                    )},
                    "candidate_group_id": batch_id,
                },
            }
            payload["seed"] = seed if seed is not None else derive_vina_seed(job_id, payload)
            jobs.append(DockingJob(
                id=job_id,
                user_id=user.id,
                protein_name=(protein_name.strip()[:255] or "Protein"),
                ligand_name=(ligand_name.strip()[:255] or "Ligand"),
                status=JobStatus.queued,
                work_dir=str(settings.storage_dir / "jobs" / job_id),
                input_json=payload,
            ))
        ensure_can_start_jobs(db, user, requested_jobs=count)
        db.add_all(jobs)
        db.commit()
        for job in jobs:
            db.refresh(job)
    except Exception:
        db.rollback()
        if created:
            shutil.rmtree(group_dir, ignore_errors=True)
        raise

    for job in jobs:
        background_tasks.add_task(execute_docking_job, job.id)
    return {
        "batch_id": batch_id,
        "submitted_count": count,
        "method": "bounded blind-docking orchestration across supplied pocket boxes",
        "jobs": [
            {
                "id": job.id,
                "batch_index": job.input_json["batch_index"],
                "status": job.status.value,
                "box": job.input_json["box"],
                "seed": job.input_json["seed"],
                "files": {"protein_sha256": protein.sha256, "ligand_sha256": ligand.sha256},
            }
            for job in jobs
        ],
        "limitations": "Each region is a separate Vina job. Candidate boxes are supplied by the user or a geometric heuristic; this route does not validate biological binding sites or compare incompatible scoring functions.",
    }
