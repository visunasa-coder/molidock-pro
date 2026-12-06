"""RDKit-backed calculations with explicit method metadata."""

from fastapi import HTTPException, status


MORGAN_RADIUS = 2
MORGAN_FP_SIZE = 2048
MAX_STRUCTURE_TEXT_LENGTH = 4000


def _rdkit():
    try:
        from rdkit import Chem, DataStructs
        from rdkit.Chem import Crippen, Lipinski, rdFingerprintGenerator, rdMolDescriptors
    except ImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="RDKit is unavailable in this runtime; cheminformatics calculations cannot be performed.",
        ) from exc
    return Chem, DataStructs, Crippen, Lipinski, rdFingerprintGenerator, rdMolDescriptors


def _rdkit_core():
    """Load descriptor-capable RDKit modules without optional fingerprint DLLs."""
    try:
        from rdkit import Chem
        from rdkit.Chem import Crippen, Lipinski, rdMolDescriptors
    except ImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="RDKit core descriptor components are unavailable in this runtime.",
        ) from exc
    return Chem, Crippen, Lipinski, rdMolDescriptors


def _validate_structure_text(value: str, *, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(status_code=422, detail=f"{field} is required")
    normalized = value.strip()
    if len(normalized) > MAX_STRUCTURE_TEXT_LENGTH:
        raise HTTPException(
            status_code=422,
            detail=f"{field} exceeds the {MAX_STRUCTURE_TEXT_LENGTH}-character limit",
        )
    return normalized


def _parse_smiles(smiles: str, *, field: str = "SMILES"):
    normalized = _validate_structure_text(smiles, field=field)
    Chem, *_ = _rdkit()
    molecule = Chem.MolFromSmiles(normalized)
    if molecule is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid {field} structure")
    return molecule


def calculate_chemistry_descriptors(smiles: str) -> dict:
    Chem, Crippen, Lipinski, rdMolDescriptors = _rdkit_core()
    molecule = Chem.MolFromSmiles(_validate_structure_text(smiles, field="SMILES"))
    if molecule is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid SMILES structure")

    return {
        "canonical_smiles": Chem.MolToSmiles(molecule, canonical=True),
        "molecular_formula": rdMolDescriptors.CalcMolFormula(molecule),
        # RDKit's public Descriptors.MolWt delegates to this same native routine;
        # importing the aggregator also loads unrelated blocked modules on some Windows systems.
        "molecular_weight_g_mol": round(float(rdMolDescriptors._CalcMolWt(molecule)), 4),
        "logp": round(float(Crippen.MolLogP(molecule)), 4),
        "tpsa_angstrom2": round(float(rdMolDescriptors.CalcTPSA(molecule)), 4),
        "h_bond_donors": int(Lipinski.NumHDonors(molecule)),
        "h_bond_acceptors": int(Lipinski.NumHAcceptors(molecule)),
        "rotatable_bonds": int(Lipinski.NumRotatableBonds(molecule)),
        "heavy_atom_count": int(molecule.GetNumHeavyAtoms()),
        "method": {
            "software": "RDKit",
            "version": _rdkit_version(),
            "descriptor_set": "RDKit standard molecular descriptors",
            "limitations": "Calculated molecular descriptors are not experimental ADMET or toxicity measurements.",
        },
    }


def _rdkit_version() -> str:
    try:
        from rdkit import rdBase
    except ImportError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="RDKit is unavailable") from exc
    return rdBase.rdkitVersion


def similarity_search(query_smiles: str, compounds: list[dict], *, limit: int = 50) -> dict:
    Chem, DataStructs, _, _, fingerprint_generator, _ = _rdkit()
    query = Chem.MolFromSmiles(_validate_structure_text(query_smiles, field="Query SMILES"))
    if query is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid query SMILES structure")
    generator = fingerprint_generator.GetMorganGenerator(radius=MORGAN_RADIUS, fpSize=MORGAN_FP_SIZE)
    query_fp = generator.GetFingerprint(query)
    hits = []
    for compound in compounds:
        smiles = _validate_structure_text(compound["smiles"], field=f"SMILES for compound '{compound['name']}'")
        molecule = Chem.MolFromSmiles(smiles)
        if molecule is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid SMILES structure for compound '{compound['name']}'",
            )
        score = DataStructs.TanimotoSimilarity(query_fp, generator.GetFingerprint(molecule))
        hits.append({"name": compound["name"], "smiles": Chem.MolToSmiles(molecule), "tanimoto": round(float(score), 6)})
    hits.sort(key=lambda hit: (-hit["tanimoto"], hit["name"].casefold()))
    return {
        "query_smiles": Chem.MolToSmiles(query),
        "fingerprint": {"type": "Morgan bit vector", "radius": MORGAN_RADIUS, "size": MORGAN_FP_SIZE},
        "similarity_metric": "Tanimoto coefficient",
        "hits": hits[:limit],
        "method": {"software": "RDKit", "version": _rdkit_version(), "limitations": "Similarity is a fingerprint-based prioritization signal, not evidence of activity or target binding."},
    }


def substructure_search(smarts: str, compounds: list[dict], *, limit: int = 50) -> dict:
    Chem, *_ = _rdkit()
    normalized_smarts = _validate_structure_text(smarts, field="SMARTS query")
    query = Chem.MolFromSmarts(normalized_smarts)
    if query is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid SMARTS query")
    matches = []
    for compound in compounds:
        smiles = _validate_structure_text(compound["smiles"], field=f"SMILES for compound '{compound['name']}'")
        molecule = Chem.MolFromSmiles(smiles)
        if molecule is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid SMILES structure for compound '{compound['name']}'",
            )
        if molecule.HasSubstructMatch(query):
            matches.append({"name": compound["name"], "smiles": Chem.MolToSmiles(molecule)})
            if len(matches) >= limit:
                break
    return {
        "smarts": normalized_smarts,
        "matches": matches,
        "method": {"software": "RDKit", "query_type": "SMARTS substructure", "limitations": "A substructure match does not imply pharmacological activity or safety."},
    }
