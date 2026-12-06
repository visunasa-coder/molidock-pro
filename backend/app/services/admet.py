from fastapi import HTTPException, status
from importlib.metadata import PackageNotFoundError, version as package_version
from pathlib import Path
import shlex
import shutil
import subprocess

from app.config import get_settings

from app.schemas import ADMETPrediction

MAX_SMILES_LENGTH = 4000


def _openbabel_smiles_is_valid(smiles: str) -> bool | None:
    """Use Open Babel only for syntax validation when RDKit's native parser cannot load."""
    binary = get_settings().obabel_binary.strip() or "obabel"
    path = Path(binary)
    argv = [str(path)] if path.is_file() else shlex.split(binary)
    if not argv or not (path.is_file() or shutil.which(argv[0])):
        return None
    try:
        result = subprocess.run(
            [*argv, f"-:{smiles}", "-ocan"], capture_output=True, text=True,
            timeout=5, check=False, shell=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return bool(result.stdout.strip())


def predict_admet(smiles: str) -> ADMETPrediction:
    if not isinstance(smiles, str) or not smiles.strip():
        raise HTTPException(status_code=422, detail="SMILES string is required")
    smiles = smiles.strip()
    if len(smiles) > MAX_SMILES_LENGTH:
        raise HTTPException(
            status_code=422,
            detail=f"SMILES string exceeds the {MAX_SMILES_LENGTH}-character limit",
        )

    try:
        from rdkit import Chem, rdBase
        from rdkit.Chem import Crippen, Lipinski, rdMolDescriptors
    except ImportError as exc:
        valid_by_openbabel = _openbabel_smiles_is_valid(smiles)
        if valid_by_openbabel is False:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid SMILES string") from exc
        try:
            installed_version = package_version("rdkit")
        except PackageNotFoundError:
            detail = "RDKit is not installed. Install the backend RDKit dependency to enable descriptor calculations."
        else:
            detail = (
                f"RDKit {installed_version} is installed, but a required native descriptor module could not load. "
                "Check Python/RDKit compatibility and Windows Code Integrity or application-control diagnostics."
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=detail,
        ) from exc

    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid SMILES string")

    # Matches RDKit's Descriptors.MolWt implementation without importing its
    # broad aggregator, which loads unrelated native modules in this runtime.
    molecular_weight = float(rdMolDescriptors._CalcMolWt(mol))
    logp = float(Crippen.MolLogP(mol))
    hbd = int(Lipinski.NumHDonors(mol))
    hba = int(Lipinski.NumHAcceptors(mol))
    tpsa = float(rdMolDescriptors.CalcTPSA(mol))
    rotatable = int(Lipinski.NumRotatableBonds(mol))

    violations = sum(
        [
            molecular_weight > 500,
            logp > 5,
            hbd > 5,
            hba > 10,
        ]
    )

    if logp < 1.5 and tpsa > 80:
        soluble_signal = "high"
    elif logp <= 4.5 and tpsa <= 140:
        soluble_signal = "moderate"
    else:
        soluble_signal = "low"

    if violations == 0 and rotatable <= 10:
        oral_signal = "strong"
    elif violations <= 1:
        oral_signal = "moderate"
    else:
        oral_signal = "weak"

    notes = [
        "Descriptor-only screening signal, not a clinical or toxicology conclusion.",
        "Use validated ADMET/QSAR models and experimental data before commercial claims.",
    ]

    return ADMETPrediction(
        smiles=smiles,
        molecular_weight=round(molecular_weight, 3),
        logp=round(logp, 3),
        h_bond_donors=hbd,
        h_bond_acceptors=hba,
        tpsa=round(tpsa, 3),
        rotatable_bonds=rotatable,
        lipinski_violations=int(violations),
        soluble_signal=soluble_signal,
        oral_druglikeness_signal=oral_signal,
        method="RDKit molecular descriptors with transparent threshold heuristics; not a validated ADMET model",
        software_version=rdBase.rdkitVersion,
        thresholds={
            "lipinski_molecular_weight_max_g_mol": 500,
            "lipinski_logp_max": 5,
            "lipinski_h_bond_donors_max": 5,
            "lipinski_h_bond_acceptors_max": 10,
            "soluble_high_logp_below": 1.5,
            "soluble_high_tpsa_above_angstrom2": 80,
            "soluble_moderate_logp_max": 4.5,
            "soluble_moderate_tpsa_max_angstrom2": 140,
            "oral_strong_rotatable_bonds_max": 10,
        },
        notes=notes,
    )

