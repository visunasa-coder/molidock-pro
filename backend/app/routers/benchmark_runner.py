"""Persistent, owner-scoped scientific benchmark execution endpoints."""

import csv
import io
import json
import math
import uuid
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Response, UploadFile, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import get_current_user, require_platform_admin
from app.models import BenchmarkRun, BenchmarkTargetResult, DockingJob, JobStatus, User
from app.services.benchmark_runner import MAX_SEEDS_PER_TARGET, MAX_TARGETS, execute_benchmark_run, sha256_file
from app.services.docking import cancel_running_process
from app.services.files import assert_inside_storage, persist_upload


router = APIRouter(
    prefix="/validation/benchmarks",
    tags=["private scientific benchmark laboratory"],
    dependencies=[Depends(require_platform_admin)],
)


class TargetManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=200)
    structure_source: str = Field(min_length=1, max_length=200)
    structure_id: str = Field(min_length=1, max_length=120)
    ligand_identifier: str = Field(min_length=1, max_length=120)
    preparation_notes: str = Field(default="", max_length=2000)
    receptor_path: str = Field(min_length=1, max_length=2048)
    ligand_path: str = Field(min_length=1, max_length=2048)
    reference_path: str = Field(min_length=1, max_length=2048)
    seeds: list[int] = Field(min_length=1, max_length=MAX_SEEDS_PER_TARGET)

    @field_validator("seeds")
    @classmethod
    def valid_seeds(cls, seeds: list[int]) -> list[int]:
        if any(isinstance(seed, bool) or not 1 <= seed <= 2_147_483_647 for seed in seeds):
            raise ValueError("Seeds must be integers from 1 to 2147483647.")
        if len(set(seeds)) != len(seeds):
            raise ValueError("Seeds must be unique within each target.")
        return seeds


class BenchmarkCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    targets: list[TargetManifest] = Field(min_length=1, max_length=MAX_TARGETS)
    box: dict = Field()
    cpu: int = Field(default=1, ge=1, le=32)
    assert_same_atom_order: bool = False


def _owned_inputs(target: TargetManifest, user_id: int) -> tuple[dict, dict]:
    storage_root = get_settings().storage_dir.resolve()
    owner_root = (storage_root / "users" / str(user_id)).resolve()
    def managed(value: str) -> Path:
        raw = Path(value)
        return assert_inside_storage(raw if raw.is_absolute() else storage_root / raw)
    paths = {
        "receptor": managed(target.receptor_path),
        "ligand": managed(target.ligand_path),
        "reference": managed(target.reference_path),
    }
    for name, path in paths.items():
        if owner_root not in path.parents:
            raise HTTPException(status_code=403, detail="Benchmark inputs must belong to the submitting user's managed storage.")
        allowed = {".pdbqt"} if name in {"receptor", "ligand"} else {".sdf", ".mol"}
        if not path.is_file() or path.suffix.lower() not in allowed:
            raise HTTPException(status_code=422, detail=f"Benchmark {name} file is unavailable or not in an accepted prepared format.")
    return paths, {f"{key}_sha256": sha256_file(value) for key, value in paths.items()}


def _row_payload(row: BenchmarkTargetResult) -> dict:
    return {
        "id": row.id,
        "target_id": row.target_id,
        "seed": row.seed,
        "status": row.status,
        "input_sha256": row.input_hashes_json,
        "job_id": row.job_id,
        "score_kcal_mol": row.score,
        "rmsd_angstrom": row.rmsd_angstrom,
        "success_2a": row.success_2a,
        "runtime_seconds": row.runtime_seconds,
        "exclusion_reason": row.exclusion_reason,
        "failure_reason": row.failure_reason,
    }


def _run_payload(run: BenchmarkRun, rows: list[BenchmarkTargetResult] | None = None) -> dict:
    payload = {
        "id": run.id,
        "title": run.title,
        "status": run.status,
        "engine": run.engine,
        "engine_version": run.engine_version,
        "parameters": run.parameters_json,
        "manifest": run.manifest_json,
        "aggregate": run.aggregate_json,
        "cancellation_requested": run.cancellation_requested,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "completed_at": run.completed_at,
    }
    if rows is not None:
        payload["results"] = [_row_payload(row) for row in rows]
    return jsonable_encoder(payload)


def _owned_run(db: Session, run_id: str, user_id: int) -> BenchmarkRun:
    run = db.scalar(select(BenchmarkRun).where(BenchmarkRun.id == run_id, BenchmarkRun.user_id == user_id))
    if run is None:
        raise HTTPException(status_code=404, detail="Benchmark run not found.")
    return run


@router.post("/inputs", status_code=status.HTTP_201_CREATED)
async def upload_benchmark_inputs(
    receptor_file: UploadFile = File(...),
    ligand_file: UploadFile = File(...),
    reference_file: UploadFile = File(...),
    user: User = Depends(get_current_user),
) -> dict:
    """Store prepared receptor/ligand PDBQT and native reference files for a manifest."""
    storage_root = get_settings().storage_dir.resolve()
    destination = storage_root / "users" / str(user.id) / "benchmark-inputs" / str(uuid.uuid4())
    try:
        receptor = await persist_upload(receptor_file, destination, {".pdbqt"})
        ligand = await persist_upload(ligand_file, destination, {".pdbqt"})
        reference = await persist_upload(reference_file, destination, {".sdf", ".mol"})
    except Exception:
        # The upload helper removes its partial file; keep prior user data untouched.
        raise
    return {
        "inputs": {
            "receptor_path": receptor.path.relative_to(storage_root).as_posix(),
            "ligand_path": ligand.path.relative_to(storage_root).as_posix(),
            "reference_path": reference.path.relative_to(storage_root).as_posix(),
        },
        "sha256": {
            "receptor": receptor.sha256,
            "ligand": ligand.sha256,
            "reference": reference.sha256,
        },
        "size_bytes": {"receptor": receptor.size_bytes, "ligand": ligand.size_bytes, "reference": reference.size_bytes},
        "limitations": "Only already-prepared PDBQT inputs are accepted; this endpoint does not prepare structures.",
    }


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def create_benchmark(
    payload: BenchmarkCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    if len({target.target_id for target in payload.targets}) != len(payload.targets):
        raise HTTPException(status_code=422, detail="Target identifiers must be unique; use multiple seeds for repeated runs of one complex.")
    required_box = {"center_x", "center_y", "center_z", "size_x", "size_y", "size_z", "exhaustiveness", "num_modes"}
    if set(payload.box) != required_box:
        raise HTTPException(status_code=422, detail="Provide center, size, exhaustiveness and num_modes for the docking box.")
    try:
        numeric = [float(payload.box[key]) for key in ("center_x", "center_y", "center_z", "size_x", "size_y", "size_z")]
        if not all(math.isfinite(value) for value in numeric) or any(value <= 0 for value in numeric[3:]):
            raise ValueError
        if not 1 <= int(payload.box["exhaustiveness"]) <= 64 or not 1 <= int(payload.box["num_modes"]) <= 20:
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError):
        raise HTTPException(status_code=422, detail="Docking box values must be finite and within supported limits.") from None

    manifests = []
    target_inputs = []
    for target in payload.targets:
        try:
            paths, hashes = _owned_inputs(target, user.id)
        except (OSError, ValueError):
            raise HTTPException(status_code=422, detail="A benchmark input could not be verified in managed storage.") from None
        manifests.append({
            "target_id": target.target_id,
            "title": target.title,
            "structure_source": target.structure_source.strip(),
            "structure_id": target.structure_id.strip(),
            "ligand_identifier": target.ligand_identifier.strip(),
            "preparation_notes": target.preparation_notes.strip(),
            "source_claim_verified": False,
            "input_sha256": hashes,
            "receptor_name": paths["receptor"].name,
            "ligand_name": paths["ligand"].name,
            "reference_name": paths["reference"].name,
            "seeds": target.seeds,
            "assert_same_atom_order": payload.assert_same_atom_order,
        })
        target_inputs.append((target, paths, hashes))

    run_id = str(uuid.uuid4())
    total_rows = sum(len(target.seeds) for target in payload.targets)
    run = BenchmarkRun(
        id=run_id,
        user_id=user.id,
        title=payload.title.strip(),
        status="queued",
        engine="AutoDock Vina",
        engine_version="",
        parameters_json={"box": payload.box, "cpu": payload.cpu},
        manifest_json=manifests,
        aggregate_json={},
        cancellation_requested=False,
    )
    db.add(run)
    for target, paths, hashes in target_inputs:
        for seed in target.seeds:
            db.add(BenchmarkTargetResult(
                run_id=run_id, target_id=target.target_id, seed=seed,
                status="queued", receptor_path=str(paths["receptor"]), ligand_path=str(paths["ligand"]),
                reference_path=str(paths["reference"]), input_hashes_json=hashes,
                job_id=None, score=None, rmsd_angstrom=None, success_2a=None, runtime_seconds=None,
                exclusion_reason="", failure_reason="", execution_key=str(uuid.uuid4()),
            ))
    db.commit()
    db.refresh(run)
    background_tasks.add_task(execute_benchmark_run, run_id)
    rows = db.scalars(select(BenchmarkTargetResult).where(BenchmarkTargetResult.run_id == run_id).order_by(BenchmarkTargetResult.target_id, BenchmarkTargetResult.seed)).all()
    return _run_payload(run, rows)


@router.get("")
def list_benchmarks(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    runs = db.scalars(select(BenchmarkRun).where(BenchmarkRun.user_id == user.id).order_by(BenchmarkRun.created_at.desc()).limit(100)).all()
    return {"runs": [_run_payload(run) for run in runs]}


@router.get("/{run_id}")
def get_benchmark(run_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    run = _owned_run(db, run_id, user.id)
    rows = db.scalars(select(BenchmarkTargetResult).where(BenchmarkTargetResult.run_id == run_id).order_by(BenchmarkTargetResult.target_id, BenchmarkTargetResult.seed)).all()
    return _run_payload(run, rows)


@router.post("/{run_id}/cancel")
def cancel_benchmark(run_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    run = _owned_run(db, run_id, user.id)
    if run.status not in {"queued", "running"}:
        raise HTTPException(status_code=409, detail="Only queued or running benchmark runs can be canceled.")
    run.cancellation_requested = True
    active = db.scalars(select(BenchmarkTargetResult).where(BenchmarkTargetResult.run_id == run_id, BenchmarkTargetResult.status == "running")).first()
    if active and active.job_id:
        if cancel_running_process(active.job_id):
            db.execute(update(DockingJob).where(DockingJob.id == active.job_id, DockingJob.user_id == user.id, DockingJob.status == JobStatus.running).values(status=JobStatus.canceled))
    db.commit()
    return _run_payload(run)


@router.get("/{run_id}/export.json")
def export_benchmark_json(run_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> Response:
    payload = get_benchmark(run_id, db, user)
    return Response(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), media_type="application/json", headers={"Content-Disposition": f'attachment; filename="molidock-benchmark-{run_id}.json"'})


@router.get("/{run_id}/export.csv")
def export_benchmark_csv(run_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> Response:
    payload = get_benchmark(run_id, db, user)
    output = io.StringIO()
    fields = ["target_id", "seed", "status", "score_kcal_mol", "rmsd_angstrom", "success_2a", "runtime_seconds", "failure_reason", "exclusion_reason", "input_sha256", "job_id"]
    writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(payload["results"])
    return Response(output.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="molidock-benchmark-{run_id}.csv"'})
