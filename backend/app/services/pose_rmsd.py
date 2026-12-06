"""Receptor-frame ligand RMSD with reference-graph automorphism mapping.

PDBQT carries atom coordinates and atom types but no ligand bond graph. Therefore
this method requires an explicit user assertion that the heavy-atom order in the
reference SDF/MOL matches the uploaded docking ligand. The reference graph supplies
chemically valid symmetry mappings; no rigid-body alignment is performed.
"""

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Iterable


MAX_REFERENCE_BYTES = 10 * 1024 * 1024
MAX_HEAVY_ATOMS = 250
MAX_AUTOMORPHISMS = 4096
MAX_MAPPING_COMPARISONS = 1_000_000
MAX_PDBQT_BYTES = 25 * 1024 * 1024
COORDINATE_ANCHOR_TOLERANCE_ANGSTROM = 0.01

VINA_ELEMENTS = {
    "C": "C", "A": "C", "N": "N", "NA": "N", "O": "O", "OA": "O",
    "S": "S", "SA": "S", "P": "P", "F": "F", "CL": "Cl", "BR": "Br",
    "I": "I", "H": "H", "HD": "H",
}


class RMSDCalculationError(ValueError):
    pass


@dataclass(frozen=True)
class PDBQTAtom:
    name: str
    element: str
    xyz: tuple[float, float, float]


def _rdkit_chem():
    try:
        from rdkit import Chem
    except ImportError as exc:
        raise RMSDCalculationError("RDKit core is unavailable; RMSD cannot be calculated.") from exc
    return Chem


def _parse_reference_structure(data: bytes):
    if not data or len(data) > MAX_REFERENCE_BYTES:
        raise RMSDCalculationError("Reference structure must be between 1 byte and 10 MiB.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RMSDCalculationError("Reference structure must be UTF-8 SDF or MOL text.") from exc
    records = [record.strip() for record in text.split("$$$$") if record.strip()]
    if len(records) != 1:
        raise RMSDCalculationError("Upload exactly one SDF/MOL reference ligand record.")
    Chem = _rdkit_chem()
    molecule = Chem.MolFromMolBlock(records[0], sanitize=True, removeHs=True, strictParsing=True)
    if molecule is None or molecule.GetNumAtoms() == 0:
        raise RMSDCalculationError("RDKit could not parse and sanitize the reference ligand graph.")
    if molecule.GetNumAtoms() > MAX_HEAVY_ATOMS:
        raise RMSDCalculationError(f"Reference ligand exceeds {MAX_HEAVY_ATOMS} heavy atoms.")
    if molecule.GetNumConformers() != 1:
        raise RMSDCalculationError("Reference ligand must contain one coordinate conformer.")
    if any(atom.GetAtomicNum() == 1 for atom in molecule.GetAtoms()):
        raise RMSDCalculationError("Reference heavy-atom structure unexpectedly retains hydrogen atoms.")
    coordinates = []
    conformer = molecule.GetConformer()
    for atom_index in range(molecule.GetNumAtoms()):
        point = conformer.GetAtomPosition(atom_index)
        xyz = (float(point.x), float(point.y), float(point.z))
        if not all(math.isfinite(value) for value in xyz):
            raise RMSDCalculationError("Reference ligand contains non-finite coordinates.")
        coordinates.append(xyz)
    return molecule, coordinates


def _parse_pdbqt(path: Path, *, first_model_only: bool) -> list[PDBQTAtom]:
    if not path.is_file():
        raise RMSDCalculationError("Required persisted ligand pose/input file is unavailable.")
    try:
        if path.stat().st_size > MAX_PDBQT_BYTES:
            raise RMSDCalculationError("PDBQT file exceeds the 25 MiB RMSD limit.")
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise RMSDCalculationError("Could not read the managed PDBQT structure.") from exc

    atoms: list[PDBQTAtom] = []
    model_started = False
    saw_model = False
    for line in lines:
        tag = line[:6].strip().upper()
        if tag == "MODEL":
            saw_model = True
            if model_started and first_model_only:
                break
            model_started = True
            continue
        if tag == "ENDMDL" and model_started and first_model_only:
            break
        if saw_model and not model_started:
            continue
        if tag not in {"ATOM", "HETATM"}:
            continue
        try:
            x, y, z = (float(line[start:end]) for start, end in ((30, 38), (38, 46), (46, 54)))
        except (ValueError, IndexError) as exc:
            raise RMSDCalculationError("PDBQT contains malformed atom coordinates.") from exc
        atom_name = line[12:16].strip()
        atom_type = line[77:79].strip().upper() if len(line) >= 79 else ""
        if not atom_type:
            fields = line.split()
            atom_type = fields[-1].upper() if fields else ""
        element = VINA_ELEMENTS.get(atom_type)
        if element is None:
            raise RMSDCalculationError(f"Unsupported PDBQT atom type '{atom_type}'.")
        if element == "H":
            continue
        if not all(math.isfinite(value) for value in (x, y, z)):
            raise RMSDCalculationError("PDBQT contains non-finite atom coordinates.")
        atoms.append(PDBQTAtom(atom_name, element, (x, y, z)))
        if len(atoms) > MAX_HEAVY_ATOMS:
            raise RMSDCalculationError(f"PDBQT ligand exceeds {MAX_HEAVY_ATOMS} heavy atoms.")
    if not atoms:
        raise RMSDCalculationError("PDBQT contains no heavy-atom coordinates.")
    return atoms


def _identity_signature(atoms: Iterable[PDBQTAtom]) -> list[str]:
    return [atom.element for atom in atoms]


def _coordinate_anchor(input_atoms: list[PDBQTAtom], reference_elements: list[str], reference_xyz: list[tuple[float, float, float]]) -> list[int]:
    """Map PDBQT input order to reference atom indices only on a unique tight anchor."""
    anchors: list[int] = []
    for atom in input_atoms:
        candidates = []
        for index, (element, xyz) in enumerate(zip(reference_elements, reference_xyz)):
            if element != atom.element:
                continue
            distance = math.sqrt(sum((atom.xyz[axis] - xyz[axis]) ** 2 for axis in range(3)))
            if distance <= COORDINATE_ANCHOR_TOLERANCE_ANGSTROM:
                candidates.append(index)
        if len(candidates) != 1:
            raise RMSDCalculationError(
                "Coordinate-anchored mapping is ambiguous or outside 0.01 Å; confirm exact atom order or provide a matching reference conformer."
            )
        anchors.append(candidates[0])
    if len(set(anchors)) != len(reference_elements):
        raise RMSDCalculationError("Coordinate-anchored mapping is not bijective across all heavy atoms.")
    return anchors


def calculate_receptor_frame_rmsd(
    reference_data: bytes,
    ligand_input_path: Path,
    pose_path: Path,
    *,
    assert_same_atom_order: bool,
) -> dict:
    """Compute minimum RMSD over reference-graph automorphisms, without pose fitting."""
    reference, reference_xyz = _parse_reference_structure(reference_data)
    input_atoms = _parse_pdbqt(ligand_input_path, first_model_only=True)
    pose_atoms = _parse_pdbqt(pose_path, first_model_only=True)
    reference_elements = [atom.GetSymbol() for atom in reference.GetAtoms()]
    if len(reference_elements) != len(input_atoms) or len(reference_elements) != len(pose_atoms):
        raise RMSDCalculationError(
            "Reference, submitted ligand and docked pose heavy-atom counts differ; atom mapping is not safe."
        )
    if _identity_signature(input_atoms) != _identity_signature(pose_atoms):
        raise RMSDCalculationError("Docked pose heavy-atom order/elements differ from the submitted ligand.")
    if [atom.name for atom in input_atoms] != [atom.name for atom in pose_atoms]:
        raise RMSDCalculationError("Docked pose atom names differ from the submitted ligand atom order.")

    try:
        anchor_map = _coordinate_anchor(input_atoms, reference_elements, reference_xyz)
        mapping_method = "unique coordinate-anchored bijection (≤0.01 Å) plus RDKit reference-graph automorphisms"
    except RMSDCalculationError:
        if not assert_same_atom_order or reference_elements != _identity_signature(input_atoms):
            raise
        anchor_map = list(range(len(reference_elements)))
        mapping_method = "user-asserted heavy-atom order plus RDKit reference-graph automorphisms"

    Chem = _rdkit_chem()
    try:
        mappings = reference.GetSubstructMatches(
            reference,
            uniquify=False,
            useChirality=True,
            maxMatches=MAX_AUTOMORPHISMS + 1,
        )
    except Exception as exc:
        raise RMSDCalculationError("Could not enumerate chemically valid reference-graph atom mappings.") from exc
    if not mappings:
        raise RMSDCalculationError("No chemically valid graph mapping exists for the reference ligand.")
    if len(mappings) > MAX_AUTOMORPHISMS:
        raise RMSDCalculationError("Reference ligand has too many graph automorphisms for bounded RMSD mapping.")
    comparisons = len(mappings) * len(reference_xyz)
    if comparisons > MAX_MAPPING_COMPARISONS:
        raise RMSDCalculationError("RMSD atom-mapping work exceeds the configured computation limit.")

    best_squared = math.inf
    best_mapping = None
    pose_xyz = [atom.xyz for atom in pose_atoms]
    for mapping in mappings:
        squared = sum(
            sum((pose_xyz[index][axis] - reference_xyz[mapping[anchor_map[index]]][axis]) ** 2 for axis in range(3))
            for index in range(len(reference_xyz))
        ) / len(reference_xyz)
        if squared < best_squared:
            best_squared = squared
            best_mapping = mapping
    assert best_mapping is not None
    return {
        "rmsd_angstrom": round(math.sqrt(best_squared), 6),
        "mapping_method": mapping_method,
        "coordinate_anchor_tolerance_angstrom": COORDINATE_ANCHOR_TOLERANCE_ANGSTROM if mapping_method.startswith("unique coordinate") else None,
        "mapping_count": len(mappings),
        "heavy_atom_count": len(reference_xyz),
        "coordinate_frame": "receptor frame preserved; no rigid-body fitting",
        "threshold_2_angstrom": math.sqrt(best_squared) < 2.0,
        "limitations": (
            "PDBQT does not encode bond orders. When input coordinates uniquely match reference atoms "
            "within the reported tolerance, this anchor maps shuffled input order; otherwise a direct "
            "identity-order mapping is used only when explicitly asserted. The reference graph supplies "
            "symmetry mappings. No rigid-body fitting is performed; this measures pose reproduction, "
            "not binding affinity or efficacy."
        ),
    }
