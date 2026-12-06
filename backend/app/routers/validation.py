import hashlib
import json
import math
from datetime import timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import DockingJob, JobStatus, User, ValidationBenchmarkRecord
from app.services.files import assert_inside_storage
from app.services.files import persist_upload
from app.services.pose_rmsd import RMSDCalculationError, calculate_receptor_frame_rmsd
from app.config import get_settings


router = APIRouter(prefix="/validation/records", tags=["scientific validation"])
ALLOWED_CATEGORIES = {"redocking", "reproducibility", "screening", "other"}


class BenchmarkRecordCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(min_length=1, max_length=36)
    title: str = Field(min_length=1, max_length=200)
    category: str = "other"
    dataset_identifier: str = Field(default="", max_length=160)
    native_ligand_identifier: str = Field(default="", max_length=120)
    notes: str = Field(default="", max_length=4000)


def _job_provenance(job: DockingJob) -> dict:
    result = job.result_json if isinstance(job.result_json, dict) else {}
    provenance = result.get("provenance") if isinstance(result.get("provenance"), dict) else {}
    software = provenance.get("software") if isinstance(provenance.get("software"), dict) else {}
    parameters = provenance.get("parameters") if isinstance(provenance.get("parameters"), dict) else {}
    inputs = provenance.get("input_sha256") if isinstance(provenance.get("input_sha256"), dict) else {}
    score = result.get("best_affinity_kcal_mol")
    if not isinstance(score, (int, float)) or not math.isfinite(score):
        raise HTTPException(status_code=409, detail="Completed job has no finite persisted docking score.")

    output_hash = None
    if job.pose_path:
        try:
            pose_path = assert_inside_storage(Path(job.pose_path))
            if pose_path.is_file():
                digest = hashlib.sha256()
                with pose_path.open("rb") as handle:
                    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                        digest.update(chunk)
                output_hash = digest.hexdigest()
        except (OSError, ValueError):
            output_hash = None

    runtime_seconds = None
    if job.created_at and job.completed_at:
        created = job.created_at.replace(tzinfo=timezone.utc) if job.created_at.tzinfo is None else job.created_at
        completed = job.completed_at.replace(tzinfo=timezone.utc) if job.completed_at.tzinfo is None else job.completed_at
        runtime_seconds = max(0.0, (completed - created).total_seconds())
    return {
        "record_origin": "integrated_application_job",
        "job_id": job.id,
        "protein_name": job.protein_name,
        "ligand_name": job.ligand_name,
        "engine": software.get("engine") or result.get("engine"),
        "engine_version": software.get("version"),
        "score_kcal_mol": float(score),
        "input_sha256": {
            "protein": inputs.get("protein"),
            "ligand": inputs.get("ligand"),
        },
        "pose_sha256": output_hash,
        "parameters": parameters,
        "runtime_seconds": runtime_seconds,
        "rmsd_angstrom": None,
        "rmsd_status": "not_calculated",
        "source_job_status": job.status.value,
    }


def _record_payload(record: ValidationBenchmarkRecord) -> dict:
    return {
        "id": record.id,
        "job_id": record.job_id,
        "title": record.title,
        "category": record.category,
        "dataset_identifier": record.dataset_identifier,
        "native_ligand_identifier": record.native_ligand_identifier,
        "notes": record.notes,
        "provenance": record.provenance_json,
        "created_at": record.created_at,
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def create_validation_record(
    payload: BenchmarkRecordCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    category = payload.category.strip().lower()
    if category not in ALLOWED_CATEGORIES:
        raise HTTPException(status_code=422, detail="Unsupported benchmark record category.")
    job = db.scalar(
        select(DockingJob).where(DockingJob.id == payload.job_id, DockingJob.user_id == user.id)
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Completed docking job not found.")
    if job.status != JobStatus.completed:
        raise HTTPException(status_code=409, detail="Only completed docking jobs can be registered.")
    provenance = _job_provenance(job)
    record = ValidationBenchmarkRecord(
        user_id=user.id,
        job_id=job.id,
        title=payload.title.strip(),
        category=category,
        dataset_identifier=payload.dataset_identifier.strip(),
        native_ligand_identifier=payload.native_ligand_identifier.strip(),
        notes=payload.notes.strip(),
        provenance_json=provenance,
    )
    db.add(record)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="This docking job is already registered.") from None
    db.refresh(record)
    return _record_payload(record)


@router.get("")
def list_validation_records(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    records = db.scalars(
        select(ValidationBenchmarkRecord)
        .where(ValidationBenchmarkRecord.user_id == user.id)
        .order_by(ValidationBenchmarkRecord.created_at.desc())
    ).all()
    return {"records": [_record_payload(record) for record in records]}


@router.get("/{record_id}/export")
def export_validation_record(
    record_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """Download the caller's persisted validation/provenance snapshot as JSON."""
    record = db.scalar(
        select(ValidationBenchmarkRecord).where(
            ValidationBenchmarkRecord.id == record_id,
            ValidationBenchmarkRecord.user_id == user.id,
        )
    )
    if record is None:
        raise HTTPException(status_code=404, detail="Validation record not found.")
    body = json.dumps(jsonable_encoder(_record_payload(record)), ensure_ascii=False, indent=2, sort_keys=True)
    return Response(
        content=body,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="molidock-validation-{record.id}.json"'},
    )


@router.post("/{record_id}/rmsd")
async def calculate_validation_record_rmsd(
    record_id: str,
    reference_ligand: UploadFile = File(...),
    assert_same_atom_order: bool = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Calculate direct receptor-frame RMSD; never superpose the docked pose."""
    record = db.scalar(
        select(ValidationBenchmarkRecord).where(
            ValidationBenchmarkRecord.id == record_id,
            ValidationBenchmarkRecord.user_id == user.id,
        )
    )
    if record is None:
        raise HTTPException(status_code=404, detail="Validation record not found.")
    job = db.scalar(
        select(DockingJob).where(
            DockingJob.id == record.job_id,
            DockingJob.user_id == user.id,
            DockingJob.status == JobStatus.completed,
        )
    )
    if job is None:
        raise HTTPException(status_code=409, detail="The associated completed job is unavailable.")
    payload = job.input_json if isinstance(job.input_json, dict) else {}
    try:
        ligand_input = assert_inside_storage(Path(str(payload.get("ligand_path") or "")))
        pose_path = assert_inside_storage(Path(job.pose_path or ""))
    except (HTTPException, OSError, ValueError):
        raise HTTPException(status_code=409, detail="Stored ligand input or docked pose is unavailable in managed storage.") from None
    if not ligand_input.is_file() or not pose_path.is_file():
        raise HTTPException(status_code=409, detail="Stored ligand input or docked pose is unavailable in managed storage.")

    filename = (reference_ligand.filename or "").lower()
    if Path(filename).suffix not in {".sdf", ".mol"}:
        raise HTTPException(status_code=400, detail="Reference ligand must be one SDF or MOL file with bond graph and coordinates.")
    storage_dir = get_settings().storage_dir
    destination = storage_dir / "validation" / str(user.id) / record.id / "references"
    try:
        stored = await persist_upload(reference_ligand, destination, {".sdf", ".mol"}, max_bytes=10 * 1024 * 1024)
        reference_bytes = stored.path.read_bytes()
    except HTTPException:
        raise
    except OSError:
        raise HTTPException(status_code=500, detail="Could not persist the reference ligand in managed storage.") from None

    provenance = dict(record.provenance_json or {})
    try:
        calculated = calculate_receptor_frame_rmsd(
            reference_bytes,
            ligand_input,
            pose_path,
            assert_same_atom_order=assert_same_atom_order,
        )
        provenance.update(calculated)
        provenance["rmsd_status"] = "calculated"
    except RMSDCalculationError as exc:
        provenance.update({
            "rmsd_angstrom": None,
            "rmsd_status": "failed",
            "rmsd_failure_reason": str(exc),
            "coordinate_frame": "not calculated",
        })
    provenance["reference_ligand"] = {
        # Expose only a storage-relative reference; absolute host paths are
        # private operational details and differ across supported platforms.
        "path": stored.path.resolve().relative_to(storage_dir.resolve()).as_posix(),
        "sha256": stored.sha256,
        "size_bytes": stored.size_bytes,
        "format": Path(stored.original_name).suffix.lower().lstrip("."),
        "same_heavy_atom_order_asserted": bool(assert_same_atom_order),
    }
    record.provenance_json = provenance
    db.add(record)
    db.commit()
    db.refresh(record)
    return _record_payload(record)
