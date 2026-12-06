"""Bounded coordinate-frame analysis for genuine multi-model PDB trajectories.

No molecular dynamics is performed here. RMSD/RMSF are calculated directly in
the supplied coordinate frame without fitting or alignment.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path


MAX_TRAJECTORY_BYTES = 50 * 1024 * 1024
MAX_FRAMES = 250
MAX_ATOMS = 10_000
MAX_TOTAL_ATOM_RECORDS = 250_000
MAX_RMSF_ATOMS_RETURNED = 100


class TrajectoryAnalysisError(ValueError):
    pass


@dataclass(frozen=True)
class TrajectoryAtom:
    identity: tuple[str, ...]
    element: str
    x: float
    y: float
    z: float


def analyze_multimodel_pdb(path: Path) -> dict:
    """Analyze MODEL/ENDMDL frames and return frame-wise RMSD/Rg and RMSF."""
    try:
        import numpy as np
    except ImportError as exc:  # pragma: no cover - exercised only in lean deployments
        raise RuntimeError("NumPy is unavailable; trajectory analysis cannot execute in this runtime.") from exc

    if path.suffix.casefold() != ".pdb":
        raise TrajectoryAnalysisError("Only multi-model PDB trajectories are supported.")
    try:
        if path.stat().st_size > MAX_TRAJECTORY_BYTES:
            raise TrajectoryAnalysisError("Trajectory exceeds the 50 MB analysis limit.")
        lines = path.read_text(encoding="ascii", errors="strict").splitlines()
    except UnicodeDecodeError as exc:
        raise TrajectoryAnalysisError("Trajectory must be an ASCII PDB file.") from exc
    except OSError as exc:
        raise TrajectoryAnalysisError("Trajectory file could not be read.") from exc

    frames: list[list[TrajectoryAtom]] = []
    current: list[TrajectoryAtom] | None = None
    current_atom_records = 0
    total_atom_records = 0
    model_count = 0
    for line_number, line in enumerate(lines, 1):
        record = line[:6].strip().upper()
        if record == "MODEL":
            if current is not None:
                raise TrajectoryAnalysisError(f"Nested MODEL record at line {line_number}.")
            model_count += 1
            if model_count > MAX_FRAMES:
                raise TrajectoryAnalysisError(f"Trajectory exceeds {MAX_FRAMES} frames.")
            current = []
            current_atom_records = 0
            continue
        if record == "ENDMDL":
            if current is None:
                raise TrajectoryAnalysisError(f"ENDMDL without MODEL at line {line_number}.")
            if not current:
                raise TrajectoryAnalysisError(f"Empty model at line {line_number}.")
            frames.append(current)
            current = None
            current_atom_records = 0
            continue
        if record not in {"ATOM", "HETATM"}:
            continue
        if current is None:
            raise TrajectoryAnalysisError("PDB trajectory atom records must be enclosed by MODEL/ENDMDL.")
        current_atom_records += 1
        total_atom_records += 1
        if current_atom_records > MAX_ATOMS:
            raise TrajectoryAnalysisError(f"A frame exceeds the {MAX_ATOMS} atom limit.")
        if total_atom_records > MAX_TOTAL_ATOM_RECORDS:
            raise TrajectoryAnalysisError(f"Trajectory exceeds the {MAX_TOTAL_ATOM_RECORDS} total atom-record limit.")
        if len(line) < 54:
            raise TrajectoryAnalysisError(f"Malformed atom coordinate record at line {line_number}.")
        atom_name = line[12:16].strip()
        residue = line[17:20].strip().upper()
        chain = line[21:22].strip() or "_"
        residue_id = line[22:27].strip()
        altloc = line[16:17].strip()
        if altloc:
            raise TrajectoryAnalysisError("Alternate-location atoms are ambiguous; provide one conformer per trajectory atom.")
        element = line[76:78].strip().upper() if len(line) >= 78 else ""
        if not element:
            letters = "".join(char for char in atom_name if char.isalpha()).upper()
            element = letters[:2] if letters[:2] in {"CL", "BR"} else letters[:1]
        if element in {"H", "D"}:
            continue
        if not atom_name or not residue or not element:
            raise TrajectoryAnalysisError(f"Missing atom identity/element at line {line_number}.")
        try:
            x, y, z = float(line[30:38]), float(line[38:46]), float(line[46:54])
        except ValueError as exc:
            raise TrajectoryAnalysisError(f"Invalid coordinates at line {line_number}.") from exc
        if not all(math.isfinite(value) for value in (x, y, z)):
            raise TrajectoryAnalysisError(f"Nonfinite coordinates at line {line_number}.")
        identity = (chain, residue_id, residue, atom_name)
        current.append(TrajectoryAtom(identity, element, x, y, z))

    if current is not None:
        raise TrajectoryAnalysisError("Final MODEL has no ENDMDL terminator.")
    if len(frames) < 2:
        raise TrajectoryAnalysisError("At least two complete PDB MODEL frames are required.")
    if any(not frame for frame in frames):
        raise TrajectoryAnalysisError("Trajectory contains a frame with no heavy atoms.")

    reference = frames[0]
    reference_ids = [atom.identity for atom in reference]
    if len(set(reference_ids)) != len(reference_ids):
        raise TrajectoryAnalysisError("Duplicate heavy-atom identities occur within a frame.")
    reference_elements = {atom.identity: atom.element for atom in reference}
    reference_set = set(reference_ids)
    for frame_index, frame in enumerate(frames[1:], 2):
        frame_ids = [atom.identity for atom in frame]
        if len(set(frame_ids)) != len(frame_ids):
            raise TrajectoryAnalysisError(f"Duplicate heavy-atom identities in frame {frame_index}.")
        if set(frame_ids) != reference_set:
            raise TrajectoryAnalysisError(f"Heavy-atom identity mismatch in frame {frame_index}.")
        for atom in frame:
            if atom.element != reference_elements[atom.identity]:
                raise TrajectoryAnalysisError(f"Element mismatch for atom {atom.identity} in frame {frame_index}.")

    ordered_ids = reference_ids
    frame_maps = [{atom.identity: atom for atom in frame} for frame in frames]
    coordinates = np.asarray(
        [[(frame[identity].x, frame[identity].y, frame[identity].z) for identity in ordered_ids]
         for frame in frame_maps],
        dtype=float,
    )
    if not np.isfinite(coordinates).all():
        raise TrajectoryAnalysisError("Trajectory has nonfinite coordinates.")
    reference_coords = coordinates[0]
    displacement = coordinates - reference_coords[None, :, :]
    rmsd = np.sqrt(np.mean(np.sum(displacement * displacement, axis=2), axis=1))
    mean_coords = np.mean(coordinates, axis=0)
    rmsf = np.sqrt(np.mean(np.sum((coordinates - mean_coords[None, :, :]) ** 2, axis=2), axis=0))
    centered = coordinates - np.mean(coordinates, axis=1, keepdims=True)
    radius_of_gyration = np.sqrt(np.mean(np.sum(centered * centered, axis=2), axis=1))

    # Fit each frame to frame 1 with a proper rotation (determinant +1).
    # Keep this incremental to avoid retaining a second frames-by-atoms cube.
    reference_centroid = np.mean(reference_coords, axis=0)
    aligned_mean = np.zeros_like(reference_coords)
    aligned_m2 = np.zeros(len(reference_coords), dtype=float)
    aligned_rmsd = []
    for frame_index, moving in enumerate(coordinates):
        moving_centroid = np.mean(moving, axis=0)
        covariance = (moving - moving_centroid).T @ (reference_coords - reference_centroid)
        left, _, right_t = np.linalg.svd(covariance)
        correction = np.eye(3)
        correction[2, 2] = 1.0 if np.linalg.det(left @ right_t) >= 0 else -1.0
        rotation = left @ correction @ right_t
        fitted = (moving - moving_centroid) @ rotation + reference_centroid
        delta_to_reference = fitted - reference_coords
        aligned_rmsd.append(np.sqrt(np.mean(np.sum(delta_to_reference * delta_to_reference, axis=1))))
        count = frame_index + 1
        delta = fitted - aligned_mean
        aligned_mean += delta / count
        aligned_m2 += np.sum(delta * (fitted - aligned_mean), axis=1)
    aligned_rmsf = np.sqrt(np.maximum(aligned_m2 / len(coordinates), 0.0))

    atom_order = np.argsort(-rmsf, kind="stable")[:MAX_RMSF_ATOMS_RETURNED]
    top_atoms = [
        {
            "chain": ordered_ids[index][0],
            "residue_id": ordered_ids[index][1],
            "residue": ordered_ids[index][2],
            "atom_name": ordered_ids[index][3],
            "element": reference_elements[ordered_ids[index]],
            "rmsf_angstrom": round(float(rmsf[index]), 5),
        }
        for index in atom_order
    ]
    aligned_atom_order = np.argsort(-aligned_rmsf, kind="stable")[:MAX_RMSF_ATOMS_RETURNED]
    top_aligned_atoms = [
        {
            "chain": ordered_ids[index][0],
            "residue_id": ordered_ids[index][1],
            "residue": ordered_ids[index][2],
            "atom_name": ordered_ids[index][3],
            "element": reference_elements[ordered_ids[index]],
            "rmsf_angstrom": round(float(aligned_rmsf[index]), 5),
        }
        for index in aligned_atom_order
    ]
    return {
        "format": "PDB multi-model",
        "frame_count": len(frames),
        "heavy_atom_count": len(reference),
        "resource_limits": {
            "max_file_bytes": MAX_TRAJECTORY_BYTES,
            "max_frames": MAX_FRAMES,
            "max_atom_records_per_frame": MAX_ATOMS,
            "max_total_atom_records": MAX_TOTAL_ATOM_RECORDS,
        },
        "atom_identity_policy": "chain, residue sequence/insertion, residue name, and atom name; atom order may differ between frames",
        "coordinate_frame_policy": "No structural fitting is applied to raw RMSD and RMSF, which retain input-frame drift. Separate aligned metrics use proper Kabsch rotation and translation to frame 1; they report internal shape deviation after removing whole-frame rigid-body motion.",
        "rmsd_to_first_frame_angstrom": [round(float(value), 5) for value in rmsd],
        "rmsd_summary_angstrom": {
            "mean": round(float(np.mean(rmsd)), 5),
            "maximum": round(float(np.max(rmsd)), 5),
        },
        "aligned_rmsd_to_first_frame_angstrom": [round(float(value), 5) for value in aligned_rmsd],
        "aligned_rmsd_summary_angstrom": {
            "mean": round(float(np.mean(aligned_rmsd)), 5),
            "maximum": round(float(np.max(aligned_rmsd)), 5),
        },
        "rmsf_summary_angstrom": {
            "mean_per_atom": round(float(np.mean(rmsf)), 5),
            "maximum": round(float(np.max(rmsf)), 5),
            "reported_atoms": min(len(top_atoms), MAX_RMSF_ATOMS_RETURNED),
        },
        "top_rmsf_atoms": top_atoms,
        "aligned_rmsf_summary_angstrom": {
            "mean_per_atom": round(float(np.mean(aligned_rmsf)), 5),
            "maximum": round(float(np.max(aligned_rmsf)), 5),
            "reported_atoms": min(len(top_aligned_atoms), MAX_RMSF_ATOMS_RETURNED),
        },
        "top_aligned_rmsf_atoms": top_aligned_atoms,
        "radius_of_gyration_angstrom": [round(float(value), 5) for value in radius_of_gyration],
        "method": {
            "software": "NumPy",
            "rmsd": "unfitted heavy-atom coordinate RMSD from frame 1",
            "rmsf": "unfitted per-atom RMS fluctuation about the trajectory mean coordinate",
            "aligned_rmsd": "heavy-atom RMSD after least-squares Kabsch rotation and translation to frame 1; reflections are prohibited",
            "aligned_rmsf": "per-atom RMS fluctuation about the mean of frame-wise Kabsch-aligned coordinates",
            "radius_of_gyration": "unweighted heavy-atom geometric radius of gyration per frame",
            "limitations": "This analyzes supplied coordinates only. It does not simulate dynamics, assign a force field, remove global drift, or validate trajectory sampling/physicality.",
        },
    }
