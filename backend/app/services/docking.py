from contextlib import contextmanager
import hashlib
import logging
import math
import os
import re
import shlex
import shutil
import subprocess
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path, PureWindowsPath

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import SessionLocal
from app.models import DockingJob, JobStatus, ScientificResourceLease
from app.services.grid import resolve_docking_box
from app.services.pdbqt import validate_ligand_pdbqt, validate_receptor_pdbqt
from app.services.reports import generate_reports
from app.services.resource_manager import (
    apply_process_limits,
    close_process_limits,
    process_limit_kwargs,
    require_admission,
)
from app.services.storage_reservations import reserve_managed_write, release_managed_write


MODE_RE = re.compile(r"^\s*(\d+)\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)?\s+(-?\d+(?:\.\d+)?)?")
VINA_VERSION_RE = re.compile(r"\bAutoDock\s+Vina\s+v?([0-9]+(?:\.[0-9]+){1,2}(?:[-+][A-Za-z0-9.-]+)?)", re.IGNORECASE)
ATOM_RECORDS = {"ATOM", "HETATM"}
HBOND_ELEMENTS = {"N", "O", "S"}
HYDROPHOBIC_ELEMENTS = {"C", "A"}
VDW_RADII_ANGSTROM = {
    "C": 1.70, "A": 1.70, "N": 1.55, "O": 1.52, "S": 1.80,
    "P": 1.80, "F": 1.47, "CL": 1.75, "BR": 1.85, "I": 1.98,
}
# Severe-overlap screen only: this conservative fraction flags gross overlaps,
# not ordinary van der Waals contacts or every unfavorable local geometry.
SEVERE_CLASH_RADIUS_FRACTION = 0.70
_RUNNING_PROCESS_LOCK = threading.Lock()
_RUNNING_PROCESSES: dict[str, subprocess.Popen[str]] = {}
logger = logging.getLogger(__name__)
_CANCEL_REQUESTED: set[str] = set()
MAX_VINA_SEED = 2_147_483_647


def derive_vina_seed(job_id: str, payload: dict) -> int:
    """Derive a stable nonzero Vina seed for reruns of the same persisted job."""
    seed_material = "\0".join(
        (
            str(job_id),
            str(payload.get("protein_sha256") or ""),
            str(payload.get("ligand_sha256") or ""),
        )
    ).encode("utf-8")
    digest = hashlib.sha256(seed_material).digest()
    return int.from_bytes(digest[:8], "big") % MAX_VINA_SEED + 1


class ProcessLocalJobLimiter:
    """Bound active docking jobs in this API worker without claiming queued jobs early."""

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._active = 0

    @contextmanager
    def slot(self, limit: int):
        if limit < 1:
            raise ValueError("Docking concurrency limit must be positive")
        with self._condition:
            while self._active >= limit:
                self._condition.wait()
            self._active += 1
        try:
            yield
        finally:
            with self._condition:
                self._active -= 1
                self._condition.notify_all()


_JOB_LIMITER = ProcessLocalJobLimiter()


class DockingDependencyError(RuntimeError):
    pass


class DockingCancelledError(RuntimeError):
    pass


def cancel_running_process(job_id: str) -> bool:
    """Terminate a running subprocess in this API worker, if one is registered."""
    with _RUNNING_PROCESS_LOCK:
        process = _RUNNING_PROCESSES.get(job_id)
        if process is None or process.poll() is not None:
            return False
        try:
            process.terminate()
        except OSError:
            return False
        _CANCEL_REQUESTED.add(job_id)
        return True


def job_cancellation_requested(job_id: str) -> bool:
    with _RUNNING_PROCESS_LOCK:
        return job_id in _CANCEL_REQUESTED


def clear_job_cancellation(job_id: str) -> None:
    with _RUNNING_PROCESS_LOCK:
        _CANCEL_REQUESTED.discard(job_id)


def _clear_job_process(job_id: str, process: subprocess.Popen[str]) -> None:
    with _RUNNING_PROCESS_LOCK:
        if _RUNNING_PROCESSES.get(job_id) is process:
            _RUNNING_PROCESSES.pop(job_id, None)


@dataclass(frozen=True)
class Atom:
    atom_name: str
    residue: str
    chain: str
    residue_number: str
    element: str
    x: float
    y: float
    z: float
    atom_type: str = ""
    partial_charge: float | None = None


def execute_docking_job(job_id: str) -> None:
    settings = get_settings()
    with _JOB_LIMITER.slot(1):
        _execute_docking_job_with_slot(job_id, settings)


def _execute_docking_job_with_slot(job_id: str, settings: Settings) -> None:
    db = SessionLocal()
    storage_reservation_id = None
    try:
        candidate = db.get(DockingJob, job_id)
        if candidate is None or candidate.status != JobStatus.queued:
            return
        estimated_storage = 128 * 1024**2
        for field in ("protein_path", "ligand_path"):
            input_path = (candidate.input_json or {}).get(field)
            if isinstance(input_path, str):
                try:
                    estimated_storage += Path(input_path).stat().st_size
                except OSError:
                    estimated_storage = 2**63
                    break
        admission = require_admission(settings, estimated_storage)
        if not admission.get("admitted"):
            candidate.error_message = f"Waiting for safe resource availability ({admission.get('reason', 'budget_reached')})."
            db.commit()
            return
        try:
            storage_reservation_id = reserve_managed_write(
                settings.storage_dir, estimated_storage, database_url=settings.database_url,
                owner_id=candidate.user_id, purpose="docking-job-output-and-preparation",
                ttl_seconds=min(3600, max(900, int(settings.job_timeout_seconds) + 120)),
            )
        except Exception as exc:
            from fastapi import HTTPException

            if isinstance(exc, HTTPException) and exc.status_code == 507:
                candidate.error_message = "Waiting for safe storage availability; output reservation was denied."
                db.commit()
                return
            raise
        payload = dict(candidate.input_json or {})
        requested_cpu = payload.get("cpu", getattr(settings, "max_parallel_cpu", 6))
        try:
            requested_cpu = max(1, int(requested_cpu))
        except (TypeError, ValueError):
            requested_cpu = 1
        payload["cpu"] = min(requested_cpu, admission["cpu_threads"])
        payload["resource_admission"] = {
            "mode": "balanced",
            "cpu_threads": payload["cpu"],
            "memory_limit_bytes": admission["memory_limit_bytes"],
            "estimated_storage_bytes": estimated_storage,
        }
        candidate.input_json = payload
        candidate.error_message = ""
        db.commit()
        job = claim_queued_job(db, job_id)
        if job is None:
            return

        pipeline = DockingPipeline(settings)
        result = pipeline.run(job)

        job.result_json = result
        job.status = JobStatus.completed
        job.pose_path = result.get("pose_path", "")
        job.report_path = result.get("report_path", "")
        job.log_path = result.get("log_path", "")
        job.completed_at = datetime.now(timezone.utc)
        job.error_message = ""

        db.add(job)
        db.commit()

    except Exception as exc:
        logger.exception("Docking worker failed for persisted job %s", job_id)
        if "job" in locals() and job:
            canceled = job_cancellation_requested(job_id)
            now = datetime.now(timezone.utc)
            db.rollback()
            db.execute(
                update(DockingJob)
                .where(DockingJob.id == job_id, DockingJob.status == JobStatus.running)
                .values(
                    status=JobStatus.canceled if canceled else JobStatus.failed,
                    error_message="" if canceled else str(exc),
                    completed_at=now,
                    updated_at=now,
                )
            )
            db.commit()
    finally:
        clear_job_cancellation(job_id)
        try:
            db.execute(
                update(ScientificResourceLease)
                .where(ScientificResourceLease.slot_name == "heavy", ScientificResourceLease.job_id == job_id)
                .values(job_id=None, updated_at=datetime.now(timezone.utc))
            )
            db.commit()
        except Exception:
            db.rollback()
        try:
            db.close()
        finally:
            release_managed_write(storage_reservation_id)


def claim_queued_job(db: Session, job_id: str) -> DockingJob | None:
    """Claim queued work under a persistent database lease shared by all workers."""
    now = datetime.now(timezone.utc)
    try:
        lease = db.get(ScientificResourceLease, "heavy")
        if lease is None:
            lease = ScientificResourceLease(slot_name="heavy", job_id=None, updated_at=now)
            db.add(lease)
            db.flush()
        acquired = db.execute(
            update(ScientificResourceLease)
            .where(ScientificResourceLease.slot_name == "heavy", ScientificResourceLease.job_id.is_(None))
            .values(job_id=job_id, updated_at=now)
        )
        if acquired.rowcount != 1:
            db.rollback()
            return None
        existing = db.scalar(select(func.count()).select_from(DockingJob).where(DockingJob.status == JobStatus.running)) or 0
        if existing:
            db.execute(
                update(ScientificResourceLease)
                .where(ScientificResourceLease.slot_name == "heavy", ScientificResourceLease.job_id == job_id)
                .values(job_id=None, updated_at=now)
            )
            db.commit()
            return None
        result = db.execute(
            update(DockingJob)
            .where(DockingJob.id == job_id, DockingJob.status == JobStatus.queued)
            .values(status=JobStatus.running, updated_at=now)
        )
        if result.rowcount != 1:
            db.execute(
                update(ScientificResourceLease)
                .where(ScientificResourceLease.slot_name == "heavy", ScientificResourceLease.job_id == job_id)
                .values(job_id=None, updated_at=now)
            )
        db.commit()
    except IntegrityError:
        db.rollback()
        return None
    if result.rowcount != 1:
        return None
    return db.get(DockingJob, job_id)


def recover_docking_jobs_once(stale_after_seconds: int = 90, max_queued: int = 1) -> list[str]:
    """Fail abandoned running jobs and return durable queued jobs for local dispatch.

    The conditional update makes recovery safe across API workers. Active executions
    refresh ``updated_at`` while waiting for the engine, and queued jobs are claimed
    atomically by ``claim_queued_job`` before execution.
    """
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=max(30, stale_after_seconds))
    db = SessionLocal()
    try:
        stale_ids = list(db.scalars(
            select(DockingJob.id).where(DockingJob.status == JobStatus.running, DockingJob.updated_at < cutoff)
        ).all())
        db.execute(
            update(DockingJob)
            .where(DockingJob.status == JobStatus.running, DockingJob.updated_at < cutoff)
            .values(
                status=JobStatus.failed,
                error_message="Worker heartbeat expired; retry this job to run it again.",
                completed_at=now,
                updated_at=now,
            )
        )
        if stale_ids:
            db.execute(
                update(ScientificResourceLease)
                .where(ScientificResourceLease.slot_name == "heavy", ScientificResourceLease.job_id.in_(stale_ids))
                .values(job_id=None, updated_at=now)
            )
        db.commit()
        return list(
            db.scalars(
                select(DockingJob.id)
                .where(DockingJob.status == JobStatus.queued)
                .order_by(DockingJob.created_at)
                .limit(max(1, max_queued))
            ).all()
        )
    finally:
        db.close()


def _refresh_job_heartbeat(job_id: str) -> bool:
    """Refresh an active worker lease only while the job remains running."""
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        updated = db.execute(
            update(DockingJob)
            .where(DockingJob.id == job_id, DockingJob.status == JobStatus.running)
            .values(updated_at=now)
        )
        db.commit()
        return updated.rowcount == 1
    finally:
        db.close()


class DockingPipeline:
    def __init__(self, settings: Settings):
        self.settings = settings

    def run(self, job: DockingJob) -> dict:
        self.job_id = job.id
        payload = dict(job.input_json or {})
        resource_admission = payload.get("resource_admission") if isinstance(payload.get("resource_admission"), dict) else {}
        self.memory_limit_bytes = int(resource_admission.get("memory_limit_bytes") or 1024**3)
        payload["box"] = dict(payload["box"])
        if payload.get("seed") is None:
            payload["seed"] = derive_vina_seed(job.id, payload)

        work_dir = self._resolve_storage_path(job.work_dir, "job workspace", must_exist=False)
        self._output_root = work_dir
        prepared_dir = work_dir / "prepared"
        output_dir = work_dir / "outputs"

        receptor_input = self._resolve_job_input(job, payload.get("protein_path"), "receptor")
        ligand_input = self._resolve_job_input(job, payload.get("ligand_path"), "ligand")

        prepared_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)

        warnings: list[str] = []
        self.preparation_provenance = {}

        receptor = self._prepare_receptor(receptor_input, prepared_dir, warnings)
        self.preparation_provenance["receptor"] = {
            "method": "validated supplied PDBQT" if receptor_input.suffix.lower() == ".pdbqt" else "configured receptor preparation",
            "input_sha256": payload.get("protein_sha256") or None,
            "prepared_sha256": hashlib.sha256(receptor.read_bytes()).hexdigest(),
        }
        payload["box"], generated_grid = resolve_docking_box(payload["box"], receptor)
        if generated_grid:
            warnings.append(
                "Docking grid was generated from the prepared receptor bounding box "
                "because the submitted grid matched the legacy default."
            )
        ligand = self._prepare_ligand(ligand_input, prepared_dir, warnings)
        self.preparation_provenance["ligand"] = getattr(self, "_ligand_preparation_provenance", {
            "method": "validated supplied PDBQT",
            "input_sha256": payload.get("ligand_sha256") or None,
            "prepared_sha256": hashlib.sha256(ligand.read_bytes()).hexdigest(),
        })

        pose_path = output_dir / "pose.pdbqt"
        log_path = output_dir / "vina.log"
        report_path = output_dir / "report.md"
        json_path = output_dir / "result.json"

        run_result = self._run_vina(receptor, ligand, pose_path, log_path, payload)

        modes = parse_vina_modes(log_path.read_text(encoding="utf-8", errors="ignore"))

        if not modes:
            modes = run_result.get("modes", [])

        if not modes:
            raise RuntimeError("Vina completed but no docking modes were parsed from the log.")

        pose_model_count = count_pose_models(pose_path)
        pose_contacts = []
        for pose_index, mode in enumerate(modes[:pose_model_count]):
            pose_contacts.append({
                "mode": mode["mode"],
                "affinity_kcal_mol": mode["affinity_kcal_mol"],
                "contacts": find_contacts(receptor, pose_path, pose_index=pose_index),
            })
        contacts = pose_contacts[0]["contacts"] if pose_contacts else find_contacts(receptor, pose_path, pose_index=0)
        warnings.extend(run_result.get("warnings", []))

        result = {
            "job_id": job.id,
            "engine": run_result.get("engine", "AutoDock Vina"),
            "best_affinity_kcal_mol": modes[0]["affinity_kcal_mol"],
            "modes": modes,
            "contacts": contacts,
            "pose_contacts": pose_contacts,
            "interaction_analysis": {
                "method": "heavy-atom distance cutoffs with receptor residue atom roles and available ligand PDBQT atom types/partial charges",
                "limitations": "Hydrogens and donor-acceptor angles are not evaluated. Hydrogen bonds and salt bridges are geometric candidates, not validated interactions or binding-energy terms.",
            },
            "warnings": warnings,
            "preparation": self.preparation_provenance,
            "pose_path": str(pose_path),
            "receptor_path": str(receptor),
            "report_path": str(report_path),
            "log_path": str(log_path),
            "result_json_path": str(json_path),
            "box": payload["box"],
            "provenance": {
                "input_sha256": {
                    "protein": payload.get("protein_sha256") or None,
                    "ligand": payload.get("ligand_sha256") or None,
                },
                "parameters": {
                    **payload["box"],
                    "cpu": run_result.get("cpu", payload.get("cpu")),
                    "seed": payload["seed"],
                },
                "software": {
                    "engine": run_result.get("engine", "AutoDock Vina"),
                    **({"version": run_result["version"]} if run_result.get("version") else {}),
                    **({"binary_sha256": run_result["engine_sha256"]} if run_result.get("engine_sha256") else {}),
                },
            },
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

        # The pipeline returns only after a complete Vina result is validated;
        # the persisted job row remains `running` until the caller commits it.
        generate_reports(job, result, report_path, json_path, result_status="completed", storage_settings=self.settings)
        from app.services.engine_registry import record_vina_execution_success

        record_vina_execution_success(
            version=run_result.get("version"),
            sha256=run_result.get("engine_sha256"),
            job_id=job.id,
        )
        return result

    def _prepare_receptor(self, source: Path, prepared_dir: Path, warnings: list[str]) -> Path:
        output = prepared_dir / "receptor.pdbqt"

        if source.suffix.lower() == ".pdbqt":
            shutil.copyfile(source, output)
            validate_receptor_pdbqt(output)
            return output

        if self.settings.prepare_receptor_binary:
            cmd = self._command(self.settings.prepare_receptor_binary) + [
                "-r",
                str(source),
                "-o",
                str(output),
                "-A",
                "hydrogens",
            ]
            self._run_command(cmd, "receptor preparation")
            validate_receptor_pdbqt(output)
            return output

        if shutil.which(self._command_name(self.settings.obabel_binary)):
            warnings.append(
                "Receptor was converted with Open Babel because PREPARE_RECEPTOR_BINARY was not configured. "
                "Validate protonation, charges, metals, cofactors, and waters before relying on results."
            )
            cmd = self._command(self.settings.obabel_binary) + [
                str(source),
                "-O",
                str(output),
                "-xr",
                "-h",
            ]
            self._run_command(cmd, "Open Babel receptor conversion")
            validate_receptor_pdbqt(output)
            return output

        raise DockingDependencyError(
            "Upload a receptor already in PDBQT format, or configure PREPARE_RECEPTOR_BINARY/Open Babel."
        )

    def _prepare_ligand(self, source: Path, prepared_dir: Path, warnings: list[str]) -> Path:
        output = prepared_dir / "ligand.pdbqt"

        if source.suffix.lower() == ".pdbqt":
            shutil.copyfile(source, output)
            validate_ligand_pdbqt(output)
            self._ligand_preparation_provenance = {
                "method": "validated supplied PDBQT",
                "input_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "prepared_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            }
            return output

        if not shutil.which(self._command_name(self.settings.obabel_binary)):
            raise DockingDependencyError("Open Babel is required to prepare non-PDBQT ligands.")

        try:
            from rdkit import Chem
            from rdkit.Chem import rdDistGeom, rdForceFieldHelpers

            source_text = source.read_text(encoding="utf-8-sig").strip()
            smiles = next((line.split()[0] for line in source_text.splitlines() if line.strip()), "")
            molecule = Chem.MolFromSmiles(smiles) if smiles else None
            if molecule is None:
                raise ValueError("The ligand input does not contain a valid SMILES structure.")
            identity_smiles = Chem.MolToSmiles(molecule, canonical=True, isomericSmiles=True)
            molecule = Chem.AddHs(molecule)
            if not rdForceFieldHelpers.MMFFHasAllMoleculeParams(molecule):
                raise ValueError("RDKit MMFF94s parameters are unavailable for this ligand.")
            seed = int(hashlib.sha256(identity_smiles.encode("utf-8")).hexdigest()[:8], 16) % 2147483646 + 1
            embedded = rdDistGeom.EmbedMolecule(molecule, randomSeed=seed)
            if embedded != 0:
                raise ValueError("RDKit could not generate a valid 3D conformer for this ligand.")
            optimization_status = rdForceFieldHelpers.MMFFOptimizeMolecule(
                molecule, maxIters=1000, mmffVariant="MMFF94s"
            )
            if optimization_status != 0:
                raise ValueError("RDKit MMFF94s geometry optimization did not converge within 1000 iterations.")
            sdf_path = prepared_dir / "ligand.sdf"
            Chem.MolToMolFile(molecule, str(sdf_path))
            round_trip = Chem.MolFromMolFile(str(sdf_path), removeHs=False)
            if round_trip is None or Chem.MolToSmiles(Chem.RemoveHs(round_trip), canonical=True, isomericSmiles=True) != identity_smiles:
                raise ValueError("The generated 3D structure did not preserve the input chemical identity and stereochemistry.")
            rdkit_version = __import__("rdkit").__version__
        except DockingDependencyError:
            raise
        except Exception as exc:
            raise DockingDependencyError(
                "RDKit 3D preparation is unavailable or failed. No ligand preparation was accepted; "
                "check the approved Python runtime and Application Control diagnostics."
            ) from exc

        warnings.append(
            "Ligand 3D coordinates were generated and MMFF94s-minimized by RDKit; Open Babel assigned Gasteiger charges and wrote PDBQT. "
            "The input stereochemistry and formal protonation state were preserved; protonation-state and tautomer enumeration were not performed."
        )

        cmd = self._command(self.settings.obabel_binary) + [
            str(sdf_path),
            "-O",
            str(output),
            "--partialcharge",
            "gasteiger",
            "-h",
        ]
        self._run_command(cmd, "Open Babel ligand preparation")
        validate_ligand_pdbqt(output)
        atoms = parse_atoms(output)
        expected_heavy_atoms = molecule.GetNumHeavyAtoms()
        if len(atoms) != expected_heavy_atoms or not any(atom.partial_charge is not None and abs(atom.partial_charge) > 1e-8 for atom in atoms):
            raise DockingDependencyError(
                "Prepared PDBQT failed heavy-atom identity or nonzero charge checks; no docking result was generated."
            )
        self._ligand_preparation_provenance = {
            "method": "RDKit ETKDG 3D conformer + MMFF94s minimization; Open Babel Gasteiger charges and PDBQT serialization",
            "input_isomeric_smiles": identity_smiles,
            "input_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "prepared_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "software": {
                "rdkit": rdkit_version,
                "openbabel": self._configured_tool_version(self.settings.obabel_binary, ["-V"]),
            },
            "parameters": {"random_seed": seed, "mmff_variant": "MMFF94s", "max_iterations": 1000, "charge_model": "Gasteiger-Marsili"},
            "validation": {"stereochemistry_round_trip": True, "heavy_atom_count": len(atoms), "nonzero_heavy_atom_charges": True},
            "limitations": ["Input protonation state retained; no pH-dependent protonation or tautomer enumeration."],
        }
        return output

    @staticmethod
    def _configured_tool_version(binary: str, arguments: list[str]) -> str | None:
        """Return a bounded version string for a configured executable without a shell."""
        command = DockingPipeline._command(binary)
        if not command:
            return None
        try:
            completed = subprocess.run(
                command + arguments,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        output = " ".join(part.strip() for part in (completed.stdout, completed.stderr) if part and part.strip())
        if completed.returncode != 0 or not output:
            return None
        return output[:200]

    def _run_vina(
        self,
        receptor: Path,
        ligand: Path,
        pose_path: Path,
        log_path: Path,
        payload: dict,
    ) -> dict:
        from app.services.engine_registry import resolve_vina_command

        runtime = resolve_vina_command(self.settings)
        if not runtime:
            raise DockingDependencyError(
                f"AutoDock Vina '{self.settings.vina_binary}' is unavailable or failed its version probe. "
                "No docking result was generated. Configure a verified Vina executable."
            )

        receptor = self._resolve_storage_path(receptor, "prepared receptor", must_exist=True)
        ligand = self._resolve_storage_path(ligand, "prepared ligand", must_exist=True)
        pose_path = self._resolve_output_path(pose_path, "pose output")
        log_path = self._resolve_output_path(log_path, "Vina log output")
        if pose_path == log_path:
            raise ValueError("Pose and log outputs must be separate files.")

        box = payload["box"]

        required = [
            "center_x",
            "center_y",
            "center_z",
            "size_x",
            "size_y",
            "size_z",
            "exhaustiveness",
            "num_modes",
        ]

        for key in required:
            if key not in box or box[key] in [None, ""]:
                raise ValueError(f"Missing or empty docking box value: {key}")

        for key in required:
            if key in ["exhaustiveness", "num_modes"]:
                box[key] = int(box[key])
            else:
                box[key] = float(box[key])

        for key in required:
            print(f"{key} = {box.get(key)}")

        seed = payload.get("seed")
        if isinstance(seed, bool) or not isinstance(seed, int) or not 1 <= seed <= MAX_VINA_SEED:
            raise ValueError("Docking seed must be an integer between 1 and 2147483647.")

        resource_admission = payload.get("resource_admission") if isinstance(payload.get("resource_admission"), dict) else {}
        cpu = min(int(payload.get("cpu", self.settings.max_parallel_cpu)), self.settings.max_parallel_cpu)
        if resource_admission.get("cpu_threads"):
            cpu = min(cpu, int(resource_admission["cpu_threads"]))

        cmd = list(runtime["argv"]) + [
            "--receptor",
            str(receptor),
            "--ligand",
            str(ligand),
            "--center_x",
            str(box["center_x"]),
            "--center_y",
            str(box["center_y"]),
            "--center_z",
            str(box["center_z"]),
            "--size_x",
            str(box["size_x"]),
            "--size_y",
            str(box["size_y"]),
            "--size_z",
            str(box["size_z"]),
            "--exhaustiveness",
            str(box["exhaustiveness"]),
            "--num_modes",
            str(box["num_modes"]),
            "--cpu",
            str(max(cpu, 1)),
            "--seed",
            str(seed),
            "--out",
            str(pose_path),
        ]

        completed = self._run_command(cmd, "AutoDock Vina docking")

        if not pose_path.exists():
            raise RuntimeError("AutoDock Vina did not produce a pose file.")

        if not log_path.exists():
            log_path.write_text(
                (completed.stdout or "") + "\n" + (completed.stderr or ""),
                encoding="utf-8",
            )

        engine_output = "\n".join(part for part in (completed.stdout, completed.stderr) if part)
        run_result = {"engine": "AutoDock Vina", "cpu": max(cpu, 1), "configured": runtime["configured"]}
        if runtime.get("sha256"):
            run_result["engine_sha256"] = runtime["sha256"]
        engine_version = parse_vina_version(engine_output)
        if engine_version:
            run_result["version"] = engine_version
        return run_result

    def _run_command(self, cmd: list[str], label: str) -> subprocess.CompletedProcess[str]:
        cmd = self._adapt_wsl_file_arguments(cmd)
        job_id = getattr(self, "job_id", None)
        memory_limit = int(getattr(self, "memory_limit_bytes", 1024**3))
        limit_handle = None
        try:
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                **process_limit_kwargs(memory_limit, self.settings.job_timeout_seconds),
            )
        except FileNotFoundError as exc:
            raise DockingDependencyError(f"Required command for {label} was not found: {cmd[0]}") from exc
        try:
            limit_handle = apply_process_limits(process, memory_limit)
        except OSError as exc:
            process.kill()
            process.communicate()
            raise RuntimeError(f"{label} was stopped because operating-system memory containment could not be enabled.") from exc
        if job_id:
            with _RUNNING_PROCESS_LOCK:
                _RUNNING_PROCESSES[job_id] = process

        try:
            started = datetime.now(timezone.utc)
            deadline = self.settings.job_timeout_seconds
            while True:
                elapsed = (datetime.now(timezone.utc) - started).total_seconds()
                remaining = deadline - elapsed
                if remaining <= 0:
                    process.kill()
                    process.communicate()
                    raise RuntimeError(f"{label} exceeded {deadline} seconds")
                try:
                    stdout, stderr = process.communicate(timeout=min(15, remaining))
                    break
                except subprocess.TimeoutExpired:
                    if job_id and job_cancellation_requested(job_id):
                        process.terminate()
                        process.communicate()
                        raise DockingCancelledError(f"{label} was canceled by the user.") from None
                    if job_id:
                        try:
                            heartbeat_refreshed = _refresh_job_heartbeat(job_id)
                        except Exception:
                            process.terminate()
                            process.communicate()
                            raise RuntimeError(
                                f"{label} stopped because its job heartbeat could not be confirmed."
                            ) from None
                        if not heartbeat_refreshed:
                            process.terminate()
                            process.communicate()
                            raise DockingCancelledError(
                                f"{label} stopped because its job was no longer running."
                            ) from None
        finally:
            if job_id:
                _clear_job_process(job_id, process)
            close_process_limits(limit_handle)

        completed = subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)

        if completed.returncode != 0:
            if job_id and job_cancellation_requested(job_id):
                raise DockingCancelledError(f"{label} was canceled by the user.")
            detail = (completed.stderr or completed.stdout or "").strip()[-2000:]
            raise RuntimeError(f"{label} failed with exit code {completed.returncode}: {detail}")

        return completed

    def _storage_root(self) -> Path:
        configured = getattr(self.settings, "storage_dir", None)
        if configured is None:
            raise ValueError("Docking storage is not configured; no engine command was started.")
        return Path(configured).expanduser().resolve()

    @staticmethod
    def _contained_by(path: Path, root: Path) -> bool:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            return False

    def _resolve_storage_path(self, value: str | Path | None, label: str, *, must_exist: bool) -> Path:
        """Resolve an application path and reject paths outside the configured storage root."""
        if value is None or not str(value).strip():
            raise ValueError(f"The {label} path is missing; no docking command was started.")
        root = self._storage_root()
        raw = Path(value).expanduser()
        if raw.is_absolute():
            resolved = raw.resolve()
        else:
            cwd_candidate = raw.resolve()
            resolved = cwd_candidate if self._contained_by(cwd_candidate, root) else (root / raw).resolve()
        if not self._contained_by(resolved, root):
            raise ValueError(f"The {label} path is outside configured application storage; no docking command was started.")
        if must_exist and (not resolved.is_file() or not os.access(resolved, os.R_OK)):
            raise ValueError(f"The {label} input is missing, not a regular file, or unreadable; no docking command was started.")
        return resolved

    def _resolve_job_input(self, job: DockingJob, value: str | Path | None, label: str) -> Path:
        resolved = self._resolve_storage_path(value, label, must_exist=True)
        work_dir = self._resolve_storage_path(job.work_dir, "job workspace", must_exist=False)
        user_id = getattr(job, "user_id", None)
        allowed_roots = [work_dir]
        storage_root = self._storage_root()
        # Auto-preparation and blind-docking uploads are staged separately from
        # the final job directory, but remain within application-owned storage.
        allowed_roots.append((storage_root / "auto-prep").resolve())
        if user_id is not None:
            allowed_roots.append((storage_root / "users" / str(user_id) / "blind-docking").resolve())
        if not any(self._contained_by(resolved, allowed) for allowed in allowed_roots):
            raise ValueError(f"The {label} input is not in an approved job-owned storage area.")
        return resolved

    def _resolve_output_path(self, value: str | Path, label: str) -> Path:
        resolved = self._resolve_storage_path(value, label, must_exist=False)
        output_root = getattr(self, "_output_root", self._storage_root())
        if not self._contained_by(resolved, output_root):
            raise ValueError(f"The {label} path is outside this job's output directory.")
        if resolved.exists():
            raise ValueError(f"The {label} already exists; refusing to overwrite a prior job artifact.")
        parent = resolved.parent
        if not parent.is_dir() or not os.access(parent, os.W_OK):
            raise ValueError(f"The {label} parent directory is missing or not writable; no docking command was started.")
        return resolved

    @staticmethod
    def _command(binary: str) -> list[str]:
        return shlex.split(binary) if binary else []

    @staticmethod
    def _adapt_wsl_file_arguments(cmd: list[str]) -> list[str]:
        """Translate file operands for a Vina executable launched through WSL.

        Configure VINA_BINARY as ``wsl.exe -e /mnt/c/.../vina``. The application
        continues to own job files on the Windows filesystem; only Vina's three
        file operands are mapped to WSL's read/write view of the same drive.
        No shell is involved and other arguments are passed unchanged.
        """
        if not cmd or Path(cmd[0]).name.lower() not in {"wsl.exe", "wsl"}:
            return cmd

        translated = list(cmd)
        file_options = {"--receptor", "--ligand", "--out"}
        for index, value in enumerate(translated):
            if value not in file_options:
                continue
            if index + 1 >= len(translated):
                raise ValueError(f"WSL docking requires an absolute path operand for {value}.")
            windows_path = PureWindowsPath(translated[index + 1])
            if not windows_path.is_absolute() or not windows_path.drive:
                raise ValueError(f"WSL docking requires absolute Windows file paths; unsupported operand for {value}.")
            drive = windows_path.drive.rstrip(":").lower()
            if len(drive) != 1 or not drive.isalpha() or windows_path.root != "\\":
                raise ValueError("WSL docking supports only absolute drive-letter paths.")
            translated[index + 1] = "/mnt/" + drive + "/" + "/".join(windows_path.parts[1:])
        return translated

    @staticmethod
    def _command_name(binary: str) -> str:
        parts = shlex.split(binary)
        return parts[0] if parts else binary


def parse_vina_modes(log_text: str) -> list[dict]:
    modes: list[dict] = []

    for line in log_text.splitlines():
        match = MODE_RE.match(line)

        if not match:
            continue

        mode = int(match.group(1))

        if mode <= 0 or mode > 100:
            continue

        affinity = float(match.group(2))
        rmsd_lb = float(match.group(3)) if match.group(3) is not None else None
        rmsd_ub = float(match.group(4)) if match.group(4) is not None else None
        if not math.isfinite(affinity) or any(
            value is not None and not math.isfinite(value)
            for value in (rmsd_lb, rmsd_ub)
        ):
            continue

        modes.append(
            {
                "mode": mode,
                "affinity_kcal_mol": affinity,
                "rmsd_lb": rmsd_lb,
                "rmsd_ub": rmsd_ub,
            }
        )

    return modes


def parse_vina_version(output: str) -> str | None:
    match = VINA_VERSION_RE.search(output)
    return match.group(1) if match else None


def count_pose_models(path: Path, maximum: int = 50) -> int:
    """Count bounded explicit MODEL records; a single structure is one pose."""
    count = 0
    with path.open("r", encoding="utf-8", errors="ignore") as handle:
        for line in handle:
            if line[:6].strip().upper() == "MODEL":
                count += 1
                if count > maximum:
                    raise ValueError(f"Pose file exceeds the {maximum}-model analysis limit.")
    return max(1, count)


def parse_atoms(path: Path, model_index: int | None = None) -> list[Atom]:
    atoms: list[Atom] = []
    has_pdbqt_types = path.suffix.casefold() == ".pdbqt"
    model_count = 0
    saw_models = False

    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        record = line[:6].strip()

        if record.upper() == "MODEL":
            saw_models = True
            model_count += 1
            continue
        if record.upper() == "ENDMDL":
            continue
        if saw_models and model_index is not None and model_count - 1 != model_index:
            continue

        if record not in ATOM_RECORDS:
            continue

        try:
            atom_name = line[12:16].strip() or "X"
            residue = line[17:20].strip() or "UNK"
            chain = line[21:22].strip() or "-"
            residue_number = line[22:26].strip() or "0"

            x = float(line[30:38])
            y = float(line[38:46])
            z = float(line[46:54])

        except (ValueError, IndexError):
            parts = line.split()

            if len(parts) < 8:
                continue

            atom_name = parts[2] if len(parts) > 2 else "X"
            residue = parts[3] if len(parts) > 3 else "UNK"
            chain = parts[4] if len(parts) > 4 else "-"
            residue_number = parts[5] if len(parts) > 5 else "0"

            try:
                x, y, z = float(parts[6]), float(parts[7]), float(parts[8])
            except (ValueError, IndexError):
                continue

        element = infer_element(atom_name)

        if element == "H" or not all(math.isfinite(value) for value in (x, y, z)):
            continue

        atom_tokens = line.split()
        atom_type = line[77:79].strip().upper() if has_pdbqt_types and len(line) >= 79 else ""
        if has_pdbqt_types and not atom_type and atom_tokens:
            atom_type = atom_tokens[-1].upper()
        partial_charge = None
        charge_text = line[70:76].strip() if has_pdbqt_types and len(line) >= 76 else ""
        if has_pdbqt_types and not charge_text and len(atom_tokens) >= 2 and atom_tokens[-1].upper() == atom_type:
            charge_text = atom_tokens[-2]
        try:
            partial_charge = float(charge_text) if charge_text else None
        except ValueError:
            partial_charge = None

        atoms.append(
            Atom(
                atom_name,
                residue,
                chain,
                residue_number,
                element,
                x,
                y,
                z,
                atom_type,
                partial_charge,
            )
        )

    return atoms


def infer_element(atom_name: str) -> str:
    cleaned = "".join(ch for ch in atom_name.upper() if ch.isalpha())

    if not cleaned:
        return "X"

    if len(cleaned) >= 2 and cleaned[:2] in {
        "CL",
        "BR",
        "NA",
        "MG",
        "ZN",
        "FE",
        "CA",
        "MN",
        "CU",
    }:
        return cleaned[:2]

    return cleaned[0]


def find_contacts(receptor_path: Path, pose_path: Path, max_contacts: int = 75, pose_index: int | None = 0) -> list[dict]:
    receptor_atoms = parse_atoms(receptor_path)
    ligand_atoms = parse_atoms(pose_path, model_index=pose_index)

    contacts: list[dict] = []
    cell_width = 5.0
    cutoff_sq = cell_width * cell_width
    receptor_grid: dict[tuple[int, int, int], list[Atom]] = {}
    for receptor in receptor_atoms:
        cell = (math.floor(receptor.x / cell_width), math.floor(receptor.y / cell_width), math.floor(receptor.z / cell_width))
        receptor_grid.setdefault(cell, []).append(receptor)

    for ligand in ligand_atoms:
        center = (math.floor(ligand.x / cell_width), math.floor(ligand.y / cell_width), math.floor(ligand.z / cell_width))
        nearby_receptor_atoms = (
            receptor
            for dx in (-1, 0, 1)
            for dy in (-1, 0, 1)
            for dz in (-1, 0, 1)
            for receptor in receptor_grid.get((center[0] + dx, center[1] + dy, center[2] + dz), ())
        )
        for receptor in nearby_receptor_atoms:
            distance_sq = (
                (ligand.x - receptor.x) ** 2
                + (ligand.y - receptor.y) ** 2
                + (ligand.z - receptor.z) ** 2
            )

            if distance_sq > cutoff_sq:
                continue

            distance = math.sqrt(distance_sq)
            interaction_type = classify_contact(ligand, receptor, distance)
            if interaction_type == "possible_hbond":
                evidence = {
                    "status": "provisional",
                    "basis": "PDBQT ligand atom typing and residue/atom-name donor-acceptor rules",
                    "ligand_atom_type": ligand.atom_type or None,
                    "donor_acceptor_angle_evaluated": False,
                    "hydrogen_positions_available": False,
                    "limitation": "Heavy-atom proximity and atom typing only; protonation and angular geometry are not validated.",
                }
            elif interaction_type == "ionic_interaction_candidate":
                evidence = {
                    "status": "provisional",
                    "basis": "ligand partial-charge threshold and recognized charged receptor side-chain atoms",
                    "ligand_partial_charge": ligand.partial_charge,
                    "formal_charge_and_protonation_validated": False,
                    "limitation": "Charge states are inferred from prepared atom charges and residue identity.",
                }
            elif interaction_type == "hydrophobic_contact":
                evidence = {
                    "status": "proximity_heuristic",
                    "basis": "carbon/aromatic atom elements within the configured distance cutoff",
                    "limitation": "Proximity does not establish hydrophobic free-energy contribution.",
                }
            else:
                evidence = {"status": "proximity_only", "basis": "heavy-atom distance screen",
                            "limitation": "No specific chemical interaction is established."}

            contacts.append(
                {
                    "residue": receptor.residue,
                    "chain": receptor.chain,
                    "residue_number": receptor.residue_number,
                    "ligand_atom": ligand.atom_name,
                    "receptor_atom": receptor.atom_name,
                    "distance_angstrom": round(distance, 3),
                    "interaction_type": interaction_type,
                    "interaction_evidence": evidence,
                    "steric_clash_candidate": _steric_clash_candidate(ligand, receptor, distance),
                    "ligand_coordinates": {"x": ligand.x, "y": ligand.y, "z": ligand.z},
                    "receptor_coordinates": {"x": receptor.x, "y": receptor.y, "z": receptor.z},
                }
            )

    contacts.sort(key=lambda item: item["distance_angstrom"])

    unique: dict[tuple[str, str, str, str], dict] = {}

    for contact in contacts:
        key = (
            contact["residue"],
            contact["chain"],
            contact["residue_number"],
            contact["interaction_type"],
        )

        unique.setdefault(key, contact)

        if len(unique) >= max_contacts:
            break

    return list(unique.values())


def classify_contact(ligand: Atom, receptor: Atom, distance: float) -> str:
    if distance <= 4.0 and _opposite_ionic_candidate(ligand, receptor):
        return "ionic_interaction_candidate"

    if distance <= 3.5 and _hbond_candidate(ligand, receptor):
        return "possible_hbond"

    if distance <= 4.2 and ligand.element in HYDROPHOBIC_ELEMENTS and receptor.element in HYDROPHOBIC_ELEMENTS:
        return "hydrophobic_contact"

    if distance <= 4.0:
        return "polar_or_vdw_contact"

    return "nearby_contact"


def _steric_clash_candidate(ligand: Atom, receptor: Atom, distance: float) -> bool:
    """Flag only very severe heavy-atom overlaps using a conservative radius screen.

    PDBQT/PDB atom typing is approximate here. This is a geometry warning for
    review, not a force-field clash score or a validated interaction judgment.
    """
    ligand_radius = VDW_RADII_ANGSTROM.get(ligand.element.upper())
    receptor_radius = VDW_RADII_ANGSTROM.get(receptor.element.upper())
    if ligand_radius is None or receptor_radius is None or not math.isfinite(distance):
        return False
    return distance < SEVERE_CLASH_RADIUS_FRACTION * (ligand_radius + receptor_radius)


def _opposite_ionic_candidate(ligand: Atom, receptor: Atom) -> bool:
    ligand_sign = 0
    if ligand.partial_charge is not None and ligand.partial_charge <= -0.35 and ligand.element in {"O", "S", "P"}:
        ligand_sign = -1
    elif ligand.partial_charge is not None and ligand.partial_charge >= 0.35 and ligand.element == "N":
        ligand_sign = 1

    residue = receptor.residue.upper()
    atom = receptor.atom_name.upper()
    receptor_sign = -1 if (residue == "ASP" and atom in {"OD1", "OD2"}) or (residue == "GLU" and atom in {"OE1", "OE2"}) else 0
    if (residue == "LYS" and atom == "NZ") or (residue == "ARG" and atom in {"NE", "NH1", "NH2"}):
        receptor_sign = 1
    return ligand_sign != 0 and receptor_sign == -ligand_sign


def _hbond_candidate(ligand: Atom, receptor: Atom) -> bool:
    ligand_type = ligand.atom_type.upper()
    ligand_donor = ligand_type == "N"
    ligand_acceptor = ligand_type in {"NA", "OA", "SA"}
    if ligand_type in {"A", "C", "O", "S", "P", "F", "CL", "BR", "I"}:
        pass
    elif ligand_type not in {"N", "NA", "OA", "SA"}:
        ligand_donor = ligand.element in HBOND_ELEMENTS
        ligand_acceptor = ligand.element in HBOND_ELEMENTS

    residue = receptor.residue.upper()
    atom = receptor.atom_name.upper()
    receptor_donor = atom == "N" and residue != "PRO"
    receptor_acceptor = atom == "O"
    receptor_donor |= (residue, atom) in {
        ("ARG", "NE"), ("ARG", "NH1"), ("ARG", "NH2"), ("ASN", "ND2"),
        ("GLN", "NE2"), ("HIS", "ND1"), ("HIS", "NE2"), ("LYS", "NZ"),
        ("SER", "OG"), ("THR", "OG1"), ("TRP", "NE1"), ("TYR", "OH"), ("CYS", "SG"),
    }
    receptor_acceptor |= (residue, atom) in {
        ("ASP", "OD1"), ("ASP", "OD2"), ("GLU", "OE1"), ("GLU", "OE2"),
        ("ASN", "OD1"), ("GLN", "OE1"), ("HIS", "ND1"), ("HIS", "NE2"),
        ("SER", "OG"), ("THR", "OG1"), ("TYR", "OH"),
    }
    if ligand_donor and receptor_acceptor or ligand_acceptor and receptor_donor:
        return True
    if ligand_type in {"N", "NA", "OA", "SA", "A", "C", "O", "S", "P", "F", "CL", "BR", "I"}:
        return False
    # Legacy PDB inputs without ligand atom typing support only generic geometry labeling.
    return ligand.element in HBOND_ELEMENTS and receptor.element in HBOND_ELEMENTS
