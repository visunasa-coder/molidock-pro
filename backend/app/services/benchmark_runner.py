"""Owner-scoped, persistent execution of user-supplied prepared redocking cases.

The runner deliberately accepts only prepared PDBQT inputs and a coordinate-bearing
SDF/MOL reference. It does not download structures or claim unexecuted targets.
"""

from __future__ import annotations

import hashlib
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select, update

from app.config import get_settings
from app.database import SessionLocal
from app.models import BenchmarkRun, BenchmarkTargetResult, DockingJob, JobStatus, User
from app.services.docking import cancel_running_process, execute_docking_job
from app.services.files import assert_inside_storage
from app.services.pose_rmsd import calculate_receptor_frame_rmsd
from app.services.subscriptions import ensure_can_start_job


MAX_TARGETS = 20
MAX_SEEDS_PER_TARGET = 5


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def execute_benchmark_run(run_id: str) -> None:
    """Execute queued target-seed rows sequentially through the standard docking path."""
    db = SessionLocal()
    try:
        claimed = db.execute(
            update(BenchmarkRun)
            .where(BenchmarkRun.id == run_id, BenchmarkRun.status == "queued")
            .values(status="running", started_at=datetime.now(timezone.utc))
        )
        db.commit()
        if claimed.rowcount != 1:
            return
        run = db.get(BenchmarkRun, run_id)
        if run is None:
            return

        results = db.scalars(
            select(BenchmarkTargetResult)
            .where(BenchmarkTargetResult.run_id == run_id, BenchmarkTargetResult.status == "queued")
            .order_by(BenchmarkTargetResult.target_id, BenchmarkTargetResult.seed)
        ).all()
        settings = get_settings()
        for row in results:
            db.refresh(run)
            if run.cancellation_requested:
                row.status = "canceled"
                row.failure_reason = "Canceled before execution."
                db.commit()
                continue

            started = time.monotonic()
            try:
                owner_root = (settings.storage_dir / "users" / str(run.user_id)).resolve()
                receptor = assert_inside_storage(Path(row.receptor_path))
                ligand = assert_inside_storage(Path(row.ligand_path))
                reference = assert_inside_storage(Path(row.reference_path))
                if any(owner_root not in path.parents for path in (receptor, ligand, reference)):
                    raise ValueError("Benchmark files must belong to the submitting user's managed storage.")
                for path, suffixes in ((receptor, {".pdbqt"}), (ligand, {".pdbqt"}), (reference, {".sdf", ".mol"})):
                    if not path.is_file() or path.suffix.lower() not in suffixes:
                        raise ValueError("A benchmark input is missing or has an unsupported prepared format.")

                input_hashes = {
                    "receptor_sha256": sha256_file(receptor),
                    "ligand_sha256": sha256_file(ligand),
                    "reference_sha256": sha256_file(reference),
                }
                work_dir = settings.storage_dir / "jobs" / str(row.execution_key)
                input_dir = work_dir / "inputs"
                input_dir.mkdir(parents=True, exist_ok=False)
                receptor_copy = input_dir / "receptor.pdbqt"
                ligand_copy = input_dir / "ligand.pdbqt"
                shutil.copyfile(receptor, receptor_copy)
                shutil.copyfile(ligand, ligand_copy)
                run_params = dict(run.parameters_json or {})
                box = dict(run_params["box"])
                job = DockingJob(
                    id=row.execution_key,
                    user_id=run.user_id,
                    protein_name=f"Benchmark {row.target_id}"[:255],
                    ligand_name=f"Benchmark {row.target_id} ligand"[:255],
                    status=JobStatus.queued,
                    work_dir=str(work_dir),
                    input_json={
                        "protein_path": str(receptor_copy),
                        "protein_sha256": input_hashes["receptor_sha256"],
                        "ligand_path": str(ligand_copy),
                        "ligand_sha256": input_hashes["ligand_sha256"],
                        "box": box,
                        "seed": row.seed,
                        "cpu": int(run_params.get("cpu", settings.max_parallel_cpu)),
                    },
                    result_json={},
                )
                owner = db.get(User, run.user_id)
                if owner is None:
                    raise ValueError("Benchmark owner account is unavailable.")
                ensure_can_start_job(db, owner)
                db.add(job)
                db.commit()
                row.status = "running"
                row.job_id = job.id
                row.input_hashes_json = input_hashes
                db.commit()

                execute_docking_job(job.id)
                db.expire_all()
                completed_job = db.get(DockingJob, job.id)
                if completed_job is None or completed_job.status != JobStatus.completed:
                    raise RuntimeError((completed_job.error_message if completed_job else "Docking job record disappeared.") or "Docking failed.")

                payload = completed_job.result_json if isinstance(completed_job.result_json, dict) else {}
                score = payload.get("best_affinity_kcal_mol")
                if isinstance(score, bool) or not isinstance(score, (int, float)):
                    raise RuntimeError("Docking result did not contain a numeric score.")
                reference_data = reference.read_bytes()
                rmsd = calculate_receptor_frame_rmsd(
                    reference_data, ligand_copy, Path(completed_job.pose_path),
                    assert_same_atom_order=bool(next((item.get("assert_same_atom_order", False) for item in (run.manifest_json or []) if item.get("target_id") == row.target_id), False)),
                )
                row.status = "completed"
                row.score = float(score)
                row.rmsd_angstrom = float(rmsd["rmsd_angstrom"])
                row.success_2a = row.rmsd_angstrom < 2.0
                row.runtime_seconds = max(0.0, time.monotonic() - started)
                row.failure_reason = ""
                row.input_hashes_json = {**input_hashes, "pose_sha256": sha256_file(Path(completed_job.pose_path))}
                provenance = payload.get("provenance") if isinstance(payload.get("provenance"), dict) else {}
                software = provenance.get("software") if isinstance(provenance.get("software"), dict) else {}
                if software.get("version"):
                    run.engine_version = str(software["version"])[:80]
                db.commit()
            except Exception as exc:
                db.rollback()
                failed = db.get(BenchmarkTargetResult, row.id)
                if failed is not None and failed.status not in {"canceled", "completed"}:
                    failed.status = "failed"
                    failed.failure_reason = str(exc)[:1000]
                    failed.runtime_seconds = max(0.0, time.monotonic() - started)
                    db.commit()

        db.expire_all()
        run = db.get(BenchmarkRun, run_id)
        if run is None:
            return
        rows = db.scalars(select(BenchmarkTargetResult).where(BenchmarkTargetResult.run_id == run_id)).all()
        evaluated = [item for item in rows if item.status == "completed" and item.rmsd_angstrom is not None]
        counts = {status: sum(item.status == status for item in rows) for status in ("queued", "running", "completed", "failed", "canceled", "excluded")}
        target_groups: dict[str, list[BenchmarkTargetResult]] = {}
        for item in rows:
            target_groups.setdefault(item.target_id, []).append(item)
        target_successes = sum(
            bool(items) and all(item.status == "completed" and item.success_2a is True for item in items)
            for items in target_groups.values()
        )
        run.aggregate_json = {
            "target_seed_rows": len(rows),
            "unique_targets": len({item.target_id for item in rows}),
            "status_counts": counts,
            "target_success_policy": "A target counts as successful only when every requested seed completed RMSD and was below 2 Å.",
            "unique_target_success_2a_numerator": target_successes,
            "unique_target_success_2a_denominator": len(target_groups),
            "unique_target_success_2a_rate": (target_successes / len(target_groups)) if target_groups else None,
            "target_seed_rmsd_evaluated_count_non_independent": len(evaluated),
            "target_seed_mean_rmsd_angstrom_non_independent": (sum(float(item.rmsd_angstrom) for item in evaluated) / len(evaluated)) if evaluated else None,
            "target_seed_rmsd_missing_count": len(rows) - len(evaluated),
        }
        run.status = "canceled" if run.cancellation_requested else ("failed" if counts["completed"] == 0 and counts["failed"] else "completed")
        run.completed_at = datetime.now(timezone.utc)
        db.commit()
    finally:
        db.close()
