"""Bounded geometry-only pocket candidates from PDB/PDBQT receptor coordinates."""

from __future__ import annotations

import itertools
import math
from collections import defaultdict


MAX_STRUCTURE_CHARS = 4_000_000
MAX_ATOMS = 25_000
MAX_GRID_POINTS = 80_000
MAX_AXIS_EXTENT = 140.0
SHELL_INNER = 2.2
SHELL_OUTER = 8.0
BIN_WIDTH = SHELL_OUTER
WATER_RESIDUES = {"HOH", "WAT", "H2O", "DOD"}
HYDROGENS = {"H", "D", "T"}
_DIRECTIONS = tuple(
    tuple(v / math.sqrt(x * x + y * y + z * z) for v in (x, y, z))
    for x, y, z in itertools.product((-1, 0, 1), repeat=3)
    if (x, y, z) != (0, 0, 0)
)


class PocketInputError(ValueError):
    """Unsafe or malformed receptor input."""


def parse_receptor_atoms(text: str) -> list[dict]:
    if not isinstance(text, str) or not text.strip():
        raise PocketInputError("Structure text is required.")
    if len(text) > MAX_STRUCTURE_CHARS:
        raise PocketInputError(f"Structure exceeds the {MAX_STRUCTURE_CHARS}-character limit.")

    atoms: list[dict] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        record = line[:6].strip().upper()
        if record not in {"ATOM", "HETATM"}:
            continue
        if len(line) < 54:
            raise PocketInputError(f"Malformed atom record on line {line_number}.")
        residue = line[17:20].strip().upper()
        if residue in WATER_RESIDUES:
            continue
        atom_name = line[12:16].strip()
        element = line[76:78].strip().upper() if len(line) >= 78 else ""
        if not element:
            element = "".join(c for c in atom_name if c.isalpha())[:1].upper()
        if element in HYDROGENS:
            continue
        try:
            xyz = tuple(float(line[start:start + 8]) for start in (30, 38, 46))
        except ValueError as exc:
            raise PocketInputError(f"Invalid atom coordinates on line {line_number}.") from exc
        if not all(math.isfinite(value) for value in xyz):
            raise PocketInputError(f"Non-finite atom coordinates on line {line_number}.")
        atoms.append({
            "xyz": xyz,
            "element": element,
            "residue": residue or "UNK",
            "chain": (line[21:22].strip() or "_"),
            "residue_number": line[22:27].strip() or "?",
        })
        if len(atoms) > MAX_ATOMS:
            raise PocketInputError(f"Structure exceeds the {MAX_ATOMS}-heavy-atom limit.")
    if len(atoms) < 8:
        raise PocketInputError("At least eight non-hydrogen receptor atoms are required.")
    return atoms


def _bin_key(xyz: tuple[float, float, float]) -> tuple[int, int, int]:
    return tuple(math.floor(value / BIN_WIDTH) for value in xyz)


def _nearby_atoms(xyz: tuple[float, float, float], bins: dict) -> list[dict]:
    key = _bin_key(xyz)
    return [atom for delta in itertools.product((-1, 0, 1), repeat=3)
            for atom in bins.get(tuple(key[i] + delta[i] for i in range(3)), ())]


def detect_pocket_candidates(
    structure_text: str,
    *,
    grid_spacing: float = 2.5,
    max_candidates: int = 5,
    min_separation: float = 6.0,
) -> dict:
    """Rank unoccupied grid points by surrounding heavy-atom angular coverage.

    This is an interpretable cavity heuristic, not a trained or validated pocket predictor.
    """
    if not 1.5 <= grid_spacing <= 4.0:
        raise PocketInputError("Grid spacing must be between 1.5 and 4.0 Å.")
    if not 1 <= max_candidates <= 8:
        raise PocketInputError("Candidate limit must be between 1 and 8.")
    if not 4.0 <= min_separation <= 12.0:
        raise PocketInputError("Candidate separation must be between 4 and 12 Å.")

    atoms = parse_receptor_atoms(structure_text)
    coords = [atom["xyz"] for atom in atoms]
    lower = tuple(min(p[i] for p in coords) for i in range(3))
    upper = tuple(max(p[i] for p in coords) for i in range(3))
    extents = tuple(upper[i] - lower[i] for i in range(3))
    if max(extents) > MAX_AXIS_EXTENT:
        raise PocketInputError(f"Coordinate extent exceeds {MAX_AXIS_EXTENT:g} Å.")
    axes = [
        [lower[i] + step * grid_spacing for step in range(int(math.floor(extents[i] / grid_spacing)) + 1)]
        for i in range(3)
    ]
    grid_count = math.prod(len(axis) for axis in axes)
    if grid_count > MAX_GRID_POINTS:
        raise PocketInputError(f"Search grid exceeds the {MAX_GRID_POINTS}-point limit; increase grid spacing.")

    bins: dict[tuple[int, int, int], list[dict]] = defaultdict(list)
    for atom in atoms:
        bins[_bin_key(atom["xyz"])].append(atom)

    scored = []
    for x, y, z in itertools.product(*axes):
        point = (x, y, z)
        shell = []
        blocked = False
        for atom in _nearby_atoms(point, bins):
            dx, dy, dz = (atom["xyz"][i] - point[i] for i in range(3))
            distance = math.sqrt(dx * dx + dy * dy + dz * dz)
            if distance < SHELL_INNER:
                blocked = True
                break
            if distance <= SHELL_OUTER:
                shell.append((atom, (dx, dy, dz), distance))
        if blocked or len(shell) < 6:
            continue

        occupied_directions = set()
        for _, vector, distance in shell:
            if distance == 0:
                continue
            unit = tuple(value / distance for value in vector)
            best_index, best_dot = max(
                enumerate(sum(unit[i] * direction[i] for i in range(3)) for direction in _DIRECTIONS),
                key=lambda item: item[1],
            )
            if best_dot >= 0.72:
                occupied_directions.add(best_index)
        coverage = len(occupied_directions) / len(_DIRECTIONS)
        if coverage < 0.18:
            continue
        score = coverage * min(1.0, len(shell) / 32.0) * 100.0
        scored.append((score, point, shell, coverage))

    scored.sort(key=lambda item: (-item[0], item[1]))
    selected = []
    for score, point, shell, coverage in scored:
        if any(math.dist(point, existing["center_angstrom"]) < min_separation for existing in selected):
            continue
        residue_atoms: dict[str, list[tuple[dict, float]]] = defaultdict(list)
        for atom, _, distance in shell:
            key = f"{atom['residue']} {atom['chain']}:{atom['residue_number']}"
            residue_atoms[key].append((atom, distance))
        residues = sorted(
            ({"residue": key, "min_distance_angstrom": round(min(d for _, d in entries), 2)}
             for key, entries in residue_atoms.items()),
            key=lambda value: value["min_distance_angstrom"],
        )[:20]
        radial = [entry[2] for entry in shell]
        dimensions = []
        for axis in range(3):
            spread = max(abs(entry[0]["xyz"][axis] - point[axis]) for entry in shell)
            dimensions.append(round(min(30.0, max(12.0, 2.0 * (spread + 1.0))), 1))
        selected.append({
            "rank": len(selected) + 1,
            "center_angstrom": [round(value, 3) for value in point],
            "estimated_box_angstrom": dimensions,
            "score": round(score, 2),
            "surrounding_heavy_atoms": len(shell),
            "directional_coverage": round(coverage, 3),
            "nearest_shell_atom_angstrom": round(min(radial), 2),
            "nearby_residues": residues,
        })
        if len(selected) >= max_candidates:
            break

    return {
        "candidates": selected,
        "atom_count": len(atoms),
        "grid_spacing_angstrom": grid_spacing,
        "method": {
            "name": "heavy-atom shell density and directional-coverage heuristic",
            "software": "MoliDock Pro geometry heuristic",
            "classification": "unvalidated geometric candidate ranking",
            "limitations": "Uses a rigid receptor coordinate snapshot and fixed distance cutoffs. Candidates are not experimentally verified binding sites, trained pocket predictions, or evidence of ligand binding. Remove bound ligands deliberately if they should not influence the geometric shell.",
        },
    }
