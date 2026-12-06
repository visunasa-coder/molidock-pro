from pathlib import Path
import hashlib
import shutil
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import desc, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import get_current_user
from app.models import DockingJob, JobStatus, User
from app.schemas import BoxParams, DockingJobOut, JobFileLinks
from app.services.docking import cancel_running_process, derive_vina_seed, execute_docking_job
from app.services.files import (
    ALLOWED_LIGAND_EXTENSIONS,
    ALLOWED_PROTEIN_EXTENSIONS,
    assert_inside_storage,
    persist_upload,
    safe_filename,
)
from app.services.subscriptions import (
    check_can_start_job,
    check_can_start_jobs,
    ensure_can_start_job,
    ensure_can_start_jobs,
)


router = APIRouter(prefix="/dock", tags=["docking"])
MAX_BATCH_DOCKING_JOBS = 20


@router.post("", response_model=DockingJobOut, status_code=status.HTTP_202_ACCEPTED)
async def create_docking_job(
    background_tasks: BackgroundTasks,
    protein_name: str = Form("Protein"),
    ligand_name: str = Form("Ligand"),
    center_x: float = Form(0),
    center_y: float = Form(0),
    center_z: float = Form(0),
    size_x: float = Form(20),
    size_y: float = Form(20),
    size_z: float = Form(20),
    exhaustiveness: int = Form(16),
    num_modes: int = Form(10),
    seed: int | None = Form(None, ge=1, le=2_147_483_647),
    ligand_smiles: str = Form(""),
    protein_file: UploadFile | None = File(None),
    ligand_file: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DockingJobOut:
    check_can_start_job(db, user)
    db.rollback()

    if protein_file is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Protein file is required")

    if ligand_file is None and not ligand_smiles.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Upload a ligand file or provide SMILES")

    box = BoxParams(
        center_x=center_x,
        center_y=center_y,
        center_z=center_z,
        size_x=size_x,
        size_y=size_y,
        size_z=size_z,
        exhaustiveness=exhaustiveness,
        num_modes=num_modes,
    )

    settings = get_settings()

    job = DockingJob(
        id=str(uuid.uuid4()),
        user_id=user.id,
        protein_name=protein_name.strip()[:255] or "Protein",
        ligand_name=ligand_name.strip()[:255] or "Ligand",
        work_dir="",
    )

    work_dir = settings.storage_dir / "jobs" / job.id
    inputs_dir = work_dir / "inputs"
    work_dir_created = False
    try:
        work_dir.mkdir(parents=True, exist_ok=False)
        work_dir_created = True
        protein = await persist_upload(protein_file, inputs_dir, ALLOWED_PROTEIN_EXTENSIONS)

        ligand_path: Path
        ligand_sha256 = ""

        if ligand_file is not None:
            ligand = await persist_upload(ligand_file, inputs_dir, ALLOWED_LIGAND_EXTENSIONS)
            ligand_path = ligand.path
            ligand_sha256 = ligand.sha256
            ligand_name = ligand.original_name
        else:
            clean_ligand_name = safe_filename(ligand_name or "ligand")
            ligand_path = inputs_dir / f"{clean_ligand_name}.smi"
            inputs_dir.mkdir(parents=True, exist_ok=True)
            ligand_path.write_text(ligand_smiles.strip() + "\n", encoding="utf-8")
            ligand_sha256 = hashlib.sha256(ligand_path.read_bytes()).hexdigest()
            ligand_name = clean_ligand_name

        job.work_dir = str(work_dir)
        job.protein_name = protein.original_name if protein_file.filename else job.protein_name
        job.ligand_name = ligand_name
        input_payload = {
            "protein_path": str(protein.path),
            "protein_sha256": protein.sha256,
            "ligand_path": str(ligand_path),
            "ligand_sha256": ligand_sha256,
            "box": box.model_dump(),
            "cpu": settings.max_parallel_cpu,
        }
        input_payload["seed"] = seed if seed is not None else derive_vina_seed(job.id, input_payload)
        job.input_json = input_payload

        ensure_can_start_job(db, user)
        db.add(job)
        db.commit()
        db.refresh(job)
    except Exception:
        db.rollback()
        if work_dir_created:
            shutil.rmtree(work_dir, ignore_errors=True)
        raise

    background_tasks.add_task(execute_docking_job, job.id)

    return serialize_job(job)


@router.post("/batch", status_code=status.HTTP_202_ACCEPTED)
async def create_batch_docking_jobs(
    background_tasks: BackgroundTasks,
    protein_file: UploadFile = File(...),
    ligand_files: list[UploadFile] = File(...),
    protein_name: str = Form("Protein"),
    center_x: float = Form(0),
    center_y: float = Form(0),
    center_z: float = Form(0),
    size_x: float = Form(20),
    size_y: float = Form(20),
    size_z: float = Form(20),
    exhaustiveness: int = Form(16),
    num_modes: int = Form(10),
    seed: int | None = Form(None, ge=1, le=2_147_483_647),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    job_count = len(ligand_files)
    if not 2 <= job_count <= MAX_BATCH_DOCKING_JOBS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"A docking batch must contain 2 to {MAX_BATCH_DOCKING_JOBS} ligand files.",
        )

    check_can_start_jobs(db, user, requested_jobs=job_count)
    db.rollback()
    box = BoxParams(
        center_x=center_x,
        center_y=center_y,
        center_z=center_z,
        size_x=size_x,
        size_y=size_y,
        size_z=size_z,
        exhaustiveness=exhaustiveness,
        num_modes=num_modes,
    )

    settings = get_settings()
    batch_id = str(uuid.uuid4())
    batch_dir = settings.storage_dir / "users" / str(user.id) / "batches" / batch_id
    batch_dir_created = False
    jobs: list[DockingJob] = []
    try:
        batch_dir.mkdir(parents=True, exist_ok=False)
        batch_dir_created = True
        protein = await persist_upload(
            protein_file,
            batch_dir / "protein",
            ALLOWED_PROTEIN_EXTENSIONS,
            max_bytes=settings.upload_limit_bytes,
        )
        total_upload_bytes = protein.size_bytes

        for index, ligand_upload in enumerate(ligand_files):
            stored_ligand = await persist_upload(
                ligand_upload,
                batch_dir / "ligands" / str(index + 1),
                ALLOWED_LIGAND_EXTENSIONS,
                max_bytes=settings.upload_limit_bytes - total_upload_bytes,
            )
            total_upload_bytes += stored_ligand.size_bytes
            job_id = str(uuid.uuid4())
            input_payload = {
                "protein_path": str(protein.path),
                "protein_sha256": protein.sha256,
                "ligand_path": str(stored_ligand.path),
                "ligand_sha256": stored_ligand.sha256,
                "box": box.model_dump(),
                "cpu": settings.max_parallel_cpu,
                "batch_id": batch_id,
                "batch_index": index + 1,
                "batch_size": job_count,
            }
            input_payload["seed"] = seed if seed is not None else derive_vina_seed(job_id, input_payload)
            jobs.append(
                DockingJob(
                    id=job_id,
                    user_id=user.id,
                    protein_name=protein.original_name if protein_file.filename else protein_name.strip()[:255] or "Protein",
                    ligand_name=stored_ligand.original_name,
                    work_dir=str(settings.storage_dir / "jobs" / job_id),
                    input_json=input_payload,
                )
            )

        ensure_can_start_jobs(db, user, requested_jobs=job_count)
        db.add_all(jobs)
        db.commit()
        for job in jobs:
            db.refresh(job)
    except Exception:
        db.rollback()
        if batch_dir_created:
            shutil.rmtree(batch_dir, ignore_errors=True)
        raise

    for job in jobs:
        background_tasks.add_task(execute_docking_job, job.id)

    return {
        "batch_id": batch_id,
        "submitted_count": len(jobs),
        "jobs": [serialize_job(job) for job in jobs],
    }


@router.get("", response_model=list[DockingJobOut])
def list_jobs(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[DockingJobOut]:
    rows = db.execute(
        select(DockingJob)
        .where(DockingJob.user_id == user.id)
        .order_by(desc(DockingJob.created_at))
        .limit(100)
    ).scalars()

    return [serialize_job(job) for job in rows]


@router.delete("/{job_id}", response_model=DockingJobOut)
def cancel_queued_job(
    job_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DockingJobOut:
    job = owned_job(db, user, job_id)
    if job.status == JobStatus.queued:
        expected_status = JobStatus.queued
    elif job.status == JobStatus.running:
        if not cancel_running_process(job_id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "No interruptible docking subprocess is registered in this API worker; "
                    "the job may be preparing inputs or running in another worker."
                ),
            )
        expected_status = JobStatus.running
    else:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only queued or running docking jobs can be canceled.",
        )

    changed = db.execute(
        update(DockingJob)
        .where(
            DockingJob.id == job_id,
            DockingJob.user_id == user.id,
            DockingJob.status == expected_status,
        )
        .values(
            status=JobStatus.canceled,
            completed_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
    )
    if changed.rowcount != 1:
        db.rollback()
        db.refresh(job)
        if job.status == JobStatus.canceled:
            return serialize_job(job)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The docking job changed state before cancellation could be recorded.",
        )

    db.commit()
    db.refresh(job)
    return serialize_job(job)


@router.get("/{job_id}", response_model=DockingJobOut)
def get_job(
    job_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DockingJobOut:
    job = owned_job(db, user, job_id)
    return serialize_job(job)


@router.post("/{job_id}/retry", response_model=DockingJobOut, status_code=status.HTTP_202_ACCEPTED)
def retry_docking_job(
    job_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DockingJobOut:
    """Create a fresh owner-scoped job from an earlier failed or canceled job."""
    previous = owned_job(db, user, job_id)
    if previous.status not in {JobStatus.failed, JobStatus.canceled}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only failed or canceled docking jobs can be retried.",
        )

    payload = dict(previous.input_json or {})
    try:
        source_protein = assert_inside_storage(Path(payload["protein_path"]))
        source_ligand = assert_inside_storage(Path(payload["ligand_path"]))
    except (KeyError, TypeError, OSError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Original docking inputs are unavailable.") from exc
    if not source_protein.is_file() or not source_ligand.is_file():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Original docking inputs are unavailable.")

    settings = get_settings()
    new_id = str(uuid.uuid4())
    work_dir = settings.storage_dir / "jobs" / new_id
    inputs_dir = work_dir / "inputs"
    created = False
    try:
        inputs_dir.mkdir(parents=True, exist_ok=False)
        created = True
        protein_target = inputs_dir / ("receptor" + source_protein.suffix.lower())
        ligand_target = inputs_dir / ("ligand" + source_ligand.suffix.lower())
        shutil.copyfile(source_protein, protein_target)
        shutil.copyfile(source_ligand, ligand_target)
        payload["protein_path"] = str(protein_target)
        payload["ligand_path"] = str(ligand_target)
        payload["protein_sha256"] = hashlib.sha256(protein_target.read_bytes()).hexdigest()
        payload["ligand_sha256"] = hashlib.sha256(ligand_target.read_bytes()).hexdigest()
        payload.pop("seed", None)
        retry = DockingJob(
            id=new_id,
            user_id=user.id,
            protein_name=previous.protein_name,
            ligand_name=previous.ligand_name,
            status=JobStatus.queued,
            input_json=payload,
            work_dir=str(work_dir),
        )
        ensure_can_start_job(db, user)
        db.add(retry)
        db.commit()
        db.refresh(retry)
    except Exception:
        db.rollback()
        if created:
            shutil.rmtree(work_dir, ignore_errors=True)
        raise

    background_tasks.add_task(execute_docking_job, retry.id)
    return serialize_job(retry)


@router.get("/{job_id}/files/{kind}")
def get_job_file(
    job_id: str,
    kind: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> FileResponse:
    job = owned_job(db, user, job_id)
    result = job.result_json or {}

    path_map = {
        "pose": job.pose_path,
        "receptor": result.get("receptor_path", ""),
        "report": job.report_path,
        "log": job.log_path,
        "result-json": result.get("result_json_path", ""),
    }

    if kind not in path_map:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown file type")

    raw_path = path_map[kind] or ""

    if not raw_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File is not available yet")

    path = Path(raw_path)
    resolved = assert_inside_storage(path)

    if not resolved.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File is missing")

    media_type = "text/plain"
    filename = resolved.name

    if kind == "result-json":
        media_type = "application/json"
        filename = f"{job.id}-result.json"

    if kind == "report":
        media_type = "text/markdown"
        filename = f"{job.id}-report.md"

    return FileResponse(resolved, media_type=media_type, filename=filename)


def owned_job(db: Session, user: User, job_id: str) -> DockingJob:
    job = db.get(DockingJob, job_id)

    if not job or job.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Docking job not found")

    return job


def serialize_job(job: DockingJob) -> DockingJobOut:
    result = job.result_json or {}
    files = JobFileLinks()

    if job.pose_path:
        files.pose = f"/dock/{job.id}/files/pose"

    if result.get("receptor_path"):
        files.receptor = f"/dock/{job.id}/files/receptor"

    if job.report_path:
        files.report = f"/dock/{job.id}/files/report"

    if job.log_path:
        files.log = f"/dock/{job.id}/files/log"

    if result.get("result_json_path"):
        files.result_json = f"/dock/{job.id}/files/result-json"

    return DockingJobOut(
        id=job.id,
        batch_id=(job.input_json or {}).get("batch_id"),
        batch_index=(job.input_json or {}).get("batch_index"),
        batch_size=(job.input_json or {}).get("batch_size"),
        seed=(job.input_json or {}).get("seed")
        or ((result.get("provenance") or {}).get("parameters") or {}).get("seed"),
        protein_name=job.protein_name,
        ligand_name=job.ligand_name,
        status=job.status,
        box=result.get("box"),
        best_affinity_kcal_mol=result.get("best_affinity_kcal_mol"),
        modes=result.get("modes", []),
        contacts=result.get("contacts", []),
        pose_contacts=result.get("pose_contacts", []),
        warnings=result.get("warnings", []),
        error_message=job.error_message or "",
        files=files,
        created_at=job.created_at,
        updated_at=job.updated_at,
        completed_at=job.completed_at,
    )
