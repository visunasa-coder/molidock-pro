"""Bounded, reproducible RDKit-based molecular design calculations."""

import math

from fastapi import HTTPException, status

from app.services.chemistry import _rdkit_core, _validate_structure_text, _rdkit_version, calculate_chemistry_descriptors


MAX_DESIGN_ATOMS = 120
MAX_CONFORMERS = 8
MAX_MM_OPTIMIZATION_ATOMS = 80
MAX_MM_OPTIMIZATION_ITERATIONS = 300
_ALERTS = (
    ("nitro", "[N+](=O)[O-]", "Nitro group; review metabolic and toxicological context."),
    ("azide", "[N-]=[N+]=N", "Azide group; review energetic/reactivity hazards."),
    ("epoxide", "[OX2r3]", "Epoxide-like three-membered oxygen ring; potentially reactive."),
    ("aldehyde", "[CX3H1](=O)[#6]", "Aldehyde motif; assess reactivity and assay interference."),
    ("Michael_acceptor", "[C,c]=[C,c][CX3](=O)[#6,#7,#8]", "Conjugated carbonyl motif; possible electrophilic reactivity."),
)


def analyze_molecule(smiles: str, *, conformer_count: int = 3, seed: int = 20261124) -> dict:
    """Canonicalize and characterize one molecule; optionally embed bounded conformers."""
    normalized = _validate_structure_text(smiles, field="SMILES")
    Chem, _, _, _ = _rdkit_core()
    from rdkit.Chem import Lipinski, rdMolDescriptors

    molecule = Chem.MolFromSmiles(normalized)
    if molecule is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid SMILES structure")
    atom_count = molecule.GetNumAtoms()
    if atom_count > MAX_DESIGN_ATOMS:
        raise HTTPException(status_code=422, detail=f"Molecule exceeds the {MAX_DESIGN_ATOMS}-atom design limit")
    if conformer_count < 0 or conformer_count > MAX_CONFORMERS:
        raise HTTPException(status_code=422, detail=f"conformer_count must be between 0 and {MAX_CONFORMERS}")
    if not 1 <= seed <= 2_147_483_647:
        raise HTTPException(status_code=422, detail="seed must be between 1 and 2147483647")

    canonical = Chem.MolToSmiles(molecule, canonical=True, isomericSmiles=True)
    try:
        from rdkit.Chem.Scaffolds import MurckoScaffold
        scaffold_mol = MurckoScaffold.GetScaffoldForMol(molecule)
        scaffold = Chem.MolToSmiles(scaffold_mol, canonical=True, isomericSmiles=True)
        scaffold_available = True
    except ImportError:
        # Some constrained Windows installs block an optional RDKit feature DLL.
        # Keep core canonicalization/descriptors available and expose this limitation.
        scaffold_mol = Chem.MolFromSmiles("")
        scaffold = None
        scaffold_available = False
    fragments = Chem.GetMolFrags(molecule, asMols=True, sanitizeFrags=True)
    fragment_smiles = sorted(
        (Chem.MolToSmiles(fragment, canonical=True, isomericSmiles=True) for fragment in fragments),
        key=lambda value: (-Chem.MolFromSmiles(value).GetNumHeavyAtoms(), value),
    )
    stereo = Chem.FindMolChiralCenters(molecule, includeUnassigned=True, includeCIP=True)
    alerts = []
    for name, smarts, explanation in _ALERTS:
        query = Chem.MolFromSmarts(smarts)
        if query is not None and molecule.HasSubstructMatch(query):
            alerts.append({"id": name, "description": explanation, "method": "RDKit SMARTS substructure heuristic"})

    base_descriptors = calculate_chemistry_descriptors(normalized)
    ro5 = {
        "molecular_weight_le_500": base_descriptors["molecular_weight_g_mol"] <= 500,
        "logp_le_5": base_descriptors["logp"] <= 5,
        "h_bond_donors_le_5": base_descriptors["h_bond_donors"] <= 5,
        "h_bond_acceptors_le_10": base_descriptors["h_bond_acceptors"] <= 10,
    }


    descriptors = {
        "formula": base_descriptors["molecular_formula"],
        "molecular_weight_g_mol": base_descriptors["molecular_weight_g_mol"],
        "logp": base_descriptors["logp"],
        "tpsa_angstrom2": round(float(rdMolDescriptors.CalcTPSA(molecule)), 4),
        "h_bond_donors": int(Lipinski.NumHDonors(molecule)),
        "h_bond_acceptors": int(Lipinski.NumHAcceptors(molecule)),
        "rotatable_bonds": int(Lipinski.NumRotatableBonds(molecule)),
        "heavy_atom_count": int(molecule.GetNumHeavyAtoms()),
        "fraction_csp3": round(float(rdMolDescriptors.CalcFractionCSP3(molecule)), 4),
        "lipinski_rule_of_five": {
            "criteria": ro5,
            "violations": sum(not passed for passed in ro5.values()),
            "method": "Rule-of-five descriptor thresholds; not a clinical or PK prediction.",
        },
    }

    conformers = []
    conformer_method = "not requested"
    conformer_availability = "not_requested"
    if conformer_count:
        try:
            from rdkit.Chem import AllChem
        except ImportError:
            conformer_method = "unavailable: RDKit conformer components could not load"
            conformer_availability = "unavailable"
        else:
            conformer_mol = Chem.AddHs(molecule)
            params = AllChem.ETKDGv3()
            params.randomSeed = seed
            params.numThreads = 1
            params.pruneRmsThresh = 0.5
            conformer_ids = list(AllChem.EmbedMultipleConfs(conformer_mol, numConfs=conformer_count, params=params))
            conformer_method = "RDKit ETKDGv3; single-threaded; RMS pruning 0.5 A"
            conformer_availability = "available"
            for index, conformer_id in enumerate(conformer_ids):
                force_field = None
                force_field_name = None
                if AllChem.MMFFHasAllMoleculeParams(conformer_mol):
                    force_field = AllChem.MMFFGetMoleculeForceField(
                        conformer_mol,
                        AllChem.MMFFGetMoleculeProperties(conformer_mol),
                        confId=conformer_id,
                    )
                    force_field_name = "MMFF94"
                elif AllChem.UFFHasAllMoleculeParams(conformer_mol):
                    force_field = AllChem.UFFGetMoleculeForceField(conformer_mol, confId=conformer_id)
                    force_field_name = "UFF"
                energy = None
                converged = False
                if force_field is not None:
                    result = force_field.Minimize(maxIts=200)
                    converged = result == 0
                    energy_value = float(force_field.CalcEnergy())
                    energy = round(energy_value, 6) if math.isfinite(energy_value) else None
                conformer = conformer_mol.GetConformer(conformer_id)
                xyz = []
                for atom_index in range(atom_count):
                    point = conformer.GetAtomPosition(atom_index)
                    xyz.append([round(float(point.x), 4), round(float(point.y), 4), round(float(point.z), 4)])
                conformers.append({
                    "rank": index + 1,
                    "seed": seed,
                    "coordinates_heavy_atoms_angstrom": xyz,
                    "force_field": force_field_name,
                    "energy_kcal_mol": energy,
                    "minimization_converged": converged if force_field_name else None,
                })

    return {
        "input_smiles": normalized,
        "canonical_smiles": canonical,
        "valid": True,
        "descriptors": descriptors,
        "scaffold": {
            "murcko_smiles": scaffold,
            "has_ring_system": scaffold_mol.GetNumAtoms() > 0 if scaffold_available else None,
            "available": scaffold_available,
            "method": "RDKit Bemis-Murcko scaffold; canonical SMILES" if scaffold_available else "Unavailable: required RDKit feature module could not load",
        },
        "fragments": fragment_smiles,
        "stereochemistry": [
            {"atom_index": int(atom_index), "assignment": assignment}
            for atom_index, assignment in stereo
        ],
        "structural_alerts": alerts,
        "conformers": conformers,
        "method": {
            "software": "RDKit",
            "version": _rdkit_version(),
            "conformer_method": conformer_method,
            "conformer_availability": conformer_availability,
            "seed": seed if conformer_count else None,
            "limitations": "Conformers are computational hypotheses, not bound poses. Force-field energies are not binding energies. SMARTS alerts are screening heuristics, and descriptor thresholds do not predict clinical ADMET or safety.",
        },
    }

def _minimize_molecule_local(
    smiles: str,
    *,
    force_field_name: str = "MMFF94",
    seed: int = 20261124,
    max_iterations: int = 200,
    budget: dict,
) -> dict:
    """Worker-side MM calculation; admission and OS containment are applied by the parent."""
    from fastapi import HTTPException, status

    from app.services.chemistry import _rdkit_core
    normalized = _validate_structure_text(smiles, field="SMILES")
    if force_field_name not in {"MMFF94", "MMFF94s", "UFF"}:
        raise HTTPException(status_code=422, detail="force_field must be MMFF94, MMFF94s, or UFF")
    if isinstance(max_iterations, bool) or not 1 <= max_iterations <= MAX_MM_OPTIMIZATION_ITERATIONS:
        raise HTTPException(status_code=422, detail=f"max_iterations must be between 1 and {MAX_MM_OPTIMIZATION_ITERATIONS}")
    if isinstance(seed, bool) or not 1 <= seed <= 2_147_483_647:
        raise HTTPException(status_code=422, detail="seed must be between 1 and 2147483647")
    Chem, *_ = _rdkit_core()
    try:
        from rdkit.Chem import AllChem
    except ImportError as exc:
        raise HTTPException(status_code=503, detail="RDKit molecular mechanics components are unavailable.") from exc

    molecule = Chem.MolFromSmiles(normalized)
    if molecule is None:
        raise HTTPException(status_code=400, detail="Invalid SMILES structure")
    heavy_atoms = molecule.GetNumHeavyAtoms()
    if heavy_atoms < 1 or heavy_atoms > MAX_MM_OPTIMIZATION_ATOMS:
        raise HTTPException(status_code=422, detail=f"Geometry optimization is limited to 1–{MAX_MM_OPTIMIZATION_ATOMS} heavy atoms")
    estimated_ram = 256 * 1024**2 + heavy_atoms * heavy_atoms * 128 * 1024
    if not budget.get("admitted") or budget.get("memory_limit_bytes", 0) < estimated_ram:
        raise HTTPException(status_code=503, detail="Molecular mechanics is waiting for sufficient free RAM for this molecule.")
    molecule = Chem.AddHs(molecule)
    parameters = AllChem.ETKDGv3()
    parameters.randomSeed = seed
    parameters.numThreads = 1
    embed_status = AllChem.EmbedMolecule(molecule, parameters)
    if embed_status != 0:
        raise HTTPException(status_code=422, detail="RDKit could not generate a valid starting geometry")

    if force_field_name.startswith("MMFF"):
        variant = "MMFF94s" if force_field_name == "MMFF94s" else "MMFF94"
        if not AllChem.MMFFHasAllMoleculeParams(molecule):
            raise HTTPException(status_code=422, detail="MMFF parameters are unavailable for one or more atoms")
        properties = AllChem.MMFFGetMoleculeProperties(molecule, mmffVariant=variant)
        force_field = AllChem.MMFFGetMoleculeForceField(molecule, properties)
    else:
        if not AllChem.UFFHasAllMoleculeParams(molecule):
            raise HTTPException(status_code=422, detail="UFF parameters are unavailable for one or more atoms")
        force_field = AllChem.UFFGetMoleculeForceField(molecule)
    if force_field is None:
        raise HTTPException(status_code=422, detail="RDKit could not construct the requested force field")

    initial_energy = float(force_field.CalcEnergy())
    if not math.isfinite(initial_energy):
        raise HTTPException(status_code=422, detail="Initial force-field energy was non-finite")
    convergence_code = int(force_field.Minimize(maxIts=max_iterations))
    final_energy = float(force_field.CalcEnergy())
    if not math.isfinite(final_energy):
        raise HTTPException(status_code=422, detail="Optimized force-field energy was non-finite")
    conformer = molecule.GetConformer()
    atoms = []
    for atom in molecule.GetAtoms():
        if atom.GetAtomicNum() == 1:
            continue
        point = conformer.GetAtomPosition(atom.GetIdx())
        atoms.append({
            "atom_index": atom.GetIdx(), "element": atom.GetSymbol(),
            "coordinates_angstrom": [round(float(point.x), 5), round(float(point.y), 5), round(float(point.z), 5)],
        })
    return {
        "input_smiles": normalized,
        "canonical_smiles": Chem.MolToSmiles(Chem.RemoveHs(molecule), canonical=True, isomericSmiles=True),
        "force_field": force_field_name,
        "energy_units": "kcal/mol",
        "initial_potential_energy": round(initial_energy, 8),
        "final_potential_energy": round(final_energy, 8),
        "converged": convergence_code == 0,
        "convergence_code": convergence_code,
        "iterations_limit": max_iterations,
        "seed": seed,
        "atom_count_heavy": heavy_atoms,
        "resource_assessment": {
            "cpu_threads": 1,
            "available_ram_at_admission_bytes": budget["available_ram_bytes"],
            "memory_limit_target_bytes": budget["memory_limit_bytes"],
            "estimated_peak_ram_bytes": estimated_ram,
            "os_memory_limit_applied": False,
        },
        "atoms": atoms,
        "method": {
            "software": "RDKit",
            "version": _rdkit_version(),
            "embedding": "ETKDGv3 with one thread",
            "force_field": force_field_name,
            "limitations": "Intramolecular force-field potential energy is not binding free energy, experimental thermodynamics, or evidence of biological activity. Results depend on generated starting conformer and parameter coverage. The operation is bounded to one molecule, one thread, 80 heavy atoms, and 300 iterations; in-process memory use is estimated but not hard-limited.",
        },
    }


def minimize_molecule(
    smiles: str,
    *,
    force_field_name: str = "MMFF94",
    seed: int = 20261124,
    max_iterations: int = 200,
    db=None,
) -> dict:
    """Validate, admit and run one MM minimization inside a contained worker process."""
    from fastapi import HTTPException

    from app.services.chemistry import _rdkit_core
    from app.services.resource_manager import execution_budget
    from app.services.scientific_execution import run_isolated_scientific_task

    normalized = _validate_structure_text(smiles, field="SMILES")
    if force_field_name not in {"MMFF94", "MMFF94s", "UFF"}:
        raise HTTPException(status_code=422, detail="force_field must be MMFF94, MMFF94s, or UFF")
    if isinstance(max_iterations, bool) or not 1 <= max_iterations <= MAX_MM_OPTIMIZATION_ITERATIONS:
        raise HTTPException(status_code=422, detail=f"max_iterations must be between 1 and {MAX_MM_OPTIMIZATION_ITERATIONS}")
    if isinstance(seed, bool) or not 1 <= seed <= 2_147_483_647:
        raise HTTPException(status_code=422, detail="seed must be between 1 and 2147483647")
    Chem, *_ = _rdkit_core()
    molecule = Chem.MolFromSmiles(normalized)
    if molecule is None:
        raise HTTPException(status_code=400, detail="Invalid SMILES structure")
    heavy_atoms = molecule.GetNumHeavyAtoms()
    if heavy_atoms < 1 or heavy_atoms > MAX_MM_OPTIMIZATION_ATOMS:
        raise HTTPException(status_code=422, detail=f"Geometry optimization is limited to 1–{MAX_MM_OPTIMIZATION_ATOMS} heavy atoms")
    budget = execution_budget()
    estimated_ram = 256 * 1024**2 + heavy_atoms * heavy_atoms * 128 * 1024
    if not budget.get("admitted") or budget.get("memory_limit_bytes", 0) < estimated_ram:
        raise HTTPException(status_code=503, detail="Molecular mechanics is waiting for sufficient free RAM for this molecule.")
    result = run_isolated_scientific_task(
        "mm_minimize",
        {"smiles": normalized, "force_field_name": force_field_name, "seed": seed,
         "max_iterations": max_iterations, "budget": budget},
        budget,
        timeout_seconds=600,
        db=db,
    )
    result["resource_assessment"]["estimated_peak_ram_bytes"] = estimated_ram
    result["resource_assessment"]["os_memory_limit_applied"] = True
    result["method"]["limitations"] = result["method"]["limitations"].replace(
        "in-process memory use is estimated but not hard-limited.",
        "the isolated worker is subject to an OS memory ceiling; CPU scheduling quotas remain platform-dependent.",
    )
    return result
