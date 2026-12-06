from fastapi import HTTPException, status

MAX_SMILES_LENGTH = 4000


def calculate_descriptors(smiles: str):
    """
    Calculate RDKit molecular descriptors without importing its broad aggregator.
    """

    if not isinstance(smiles, str) or not smiles.strip():
        raise HTTPException(status_code=422, detail="SMILES string is required")
    normalized = smiles.strip()
    if len(normalized) > MAX_SMILES_LENGTH:
        raise HTTPException(
            status_code=422,
            detail=f"SMILES string exceeds the {MAX_SMILES_LENGTH}-character limit",
        )

    try:
        from rdkit import Chem
        from rdkit.Chem import Crippen, Lipinski, rdMolDescriptors
    except ImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="RDKit is unavailable in this runtime; molecular descriptors cannot be calculated.",
        ) from exc

    mol = Chem.MolFromSmiles(normalized)

    if mol is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid SMILES string")

    return {
        # RDKit's public Descriptors.MolWt wrapper delegates to this routine.
        "MolecularWeight": round(float(rdMolDescriptors._CalcMolWt(mol)), 2),
        "LogP": round(Crippen.MolLogP(mol), 2),
        "TPSA": round(rdMolDescriptors.CalcTPSA(mol), 2),
        "HBD": Lipinski.NumHDonors(mol),
        "HBA": Lipinski.NumHAcceptors(mol),
        "RotatableBonds": Lipinski.NumRotatableBonds(mol),
        "HeavyAtoms": mol.GetNumHeavyAtoms(),
        "RingCount": rdMolDescriptors.CalcNumRings(mol),
        "FractionCSP3": round(rdMolDescriptors.CalcFractionCSP3(mol), 2),
    }
