"""Capability-specific RDKit probes; optional native modules fail independently."""

from importlib import import_module, metadata
import math
from copy import deepcopy
from functools import lru_cache

from fastapi import HTTPException


def _probe(name: str, operation) -> dict:
    try:
        detail = operation()
    except Exception as exc:  # Native import failures are platform-specific.
        message = str(exc).casefold()
        blocked = any(marker in message for marker in ("application control", "code integrity", "winerror 4551"))
        return {
            "id": name,
            "available": False,
            "installed": True,
            "importable": False if blocked else None,
            "executable": False,
            "security_blocked": blocked,
            "scientifically_verified": False,
            "scientific_validation": "not_assessed",
            "status": "blocked_by_application_control" if blocked else "unavailable",
            "detail": (
                "A required native RDKit module was blocked by Windows application-control or Code Integrity policy. "
                "Keep protections enabled and request an approved signed distribution; review Windows security diagnostics."
                if blocked else "Required RDKit capability could not be loaded or its bounded smoke operation failed."
            ),
        }
    return {
        "id": name,
        "available": True,
        "installed": True,
        "importable": True,
        "executable": True,
        "security_blocked": False,
        "scientifically_verified": False,
        "scientific_validation": "not_assessed",
        "status": "runtime_smoke_passed",
        "detail": detail,
    }


@lru_cache(maxsize=1)
def _probe_rdkit_capabilities_cached() -> dict:
    try:
        installed_version = metadata.version("rdkit")
    except metadata.PackageNotFoundError:
        return {
            "installed": False, "importable": False, "executable": False,
            "security_blocked": False, "scientifically_verified": False,
            "scientific_validation": "not_assessed", "version": None,
            "capabilities": [], "status": "not_installed",
        }

    def chemistry():
        chem = import_module("rdkit.Chem")
        return chem, chem.MolFromSmiles("CCO")

    base_result = _probe("smiles_parsing", lambda: "ethanol SMILES parsed" if chemistry()[1] is not None else (_ for _ in ()).throw(ValueError()))

    def canonicalization():
        chem, mol = chemistry()
        if mol is None:
            raise ValueError
        return chem.MolToSmiles(mol)

    def descriptors():
        chem, mol = chemistry()
        desc = import_module("rdkit.Chem.rdMolDescriptors")
        crippen = import_module("rdkit.Chem.Crippen")
        lipinski = import_module("rdkit.Chem.Lipinski")
        return f"MW={desc._CalcMolWt(mol):.3f}; LogP={crippen.MolLogP(mol):.3f}; TPSA={desc.CalcTPSA(mol):.1f}; HBD={lipinski.NumHDonors(mol)}; HBA={lipinski.NumHAcceptors(mol)}"

    def fingerprints():
        chem, mol = chemistry()
        generator = import_module("rdkit.Chem.rdFingerprintGenerator")
        data_structs = import_module("rdkit.DataStructs")
        fp = generator.GetMorganGenerator(radius=2, fpSize=256).GetFingerprint(mol)
        comparison = generator.GetMorganGenerator(radius=2, fpSize=256).GetFingerprint(chem.MolFromSmiles("CC"))
        return f"Morgan fingerprint; ethanol/ethane Tanimoto={data_structs.TanimotoSimilarity(fp, comparison):.3f}"

    def substructure():
        chem, mol = chemistry()
        query = chem.MolFromSmarts("CO")
        return f"ethanol C-O query matched={mol.HasSubstructMatch(query)}"

    def filter_catalog():
        module = import_module("rdkit.Chem.rdfiltercatalog")
        params = module.FilterCatalogParams()
        params.AddCatalog(module.FilterCatalogParams.FilterCatalogs.PAINS_A)
        catalog = module.FilterCatalog(params)
        matches = catalog.GetMatches(chemistry()[1])
        return f"PAINS-A catalog entries={catalog.GetNumEntries()}; ethanol matches={len(matches)}"

    def scaffold():
        chem, mol = chemistry()
        module = import_module("rdkit.Chem.Scaffolds.MurckoScaffold")
        return chem.MolToSmiles(module.GetScaffoldForMol(mol))

    def conformer_and_forcefield():
        chem, mol = chemistry()
        mol = chem.AddHs(mol)
        rd_dist = import_module("rdkit.Chem.rdDistGeom")
        ff = import_module("rdkit.Chem.rdForceFieldHelpers")
        result = rd_dist.EmbedMolecule(mol, randomSeed=20261126)
        if result != 0:
            raise RuntimeError("Conformer embedding failed")
        if not ff.MMFFHasAllMoleculeParams(mol):
            raise RuntimeError("MMFF parameters unavailable for probe molecule")
        ff.MMFFOptimizeMolecule(mol, maxIters=100)
        return "one seeded ethanol conformer embedded and MMFF-optimized"

    def charges():
        chem, mol = chemistry()
        module = import_module("rdkit.Chem.rdPartialCharges")
        module.ComputeGasteigerCharges(mol)
        values = [float(atom.GetProp("_GasteigerCharge")) for atom in mol.GetAtoms()]
        if not values or not all(math.isfinite(value) for value in values):
            raise RuntimeError("Partial charge values were not finite")
        return f"Gasteiger charges computed for {len(values)} atoms"

    def pharmacophore():
        from pathlib import Path
        from rdkit import RDConfig
        chem, mol = chemistry()
        module = import_module("rdkit.Chem.rdMolChemicalFeatures")
        feature_file = Path(RDConfig.RDDataDir) / "BaseFeatures.fdef"
        factory = module.BuildFeatureFactory(str(feature_file))
        return f"{len(factory.GetFeaturesForMol(mol))} features from ethanol"

    capabilities = [
        base_result,
        _probe("canonicalization", canonicalization),
        _probe("molecular_descriptors_lipinski", descriptors),
        _probe("fingerprints_similarity", fingerprints),
        _probe("substructure_matching", substructure),
        _probe("chemical_filter_catalog", filter_catalog),
        _probe("structural_alerts", filter_catalog),
        _probe("scaffold_extraction", scaffold),
        _probe("conformer_generation_forcefield", conformer_and_forcefield),
        _probe("partial_charges", charges),
        _probe("pharmacophore_features", pharmacophore),
        _probe("molecular_alignment", lambda: import_module("rdkit.Chem.rdMolAlign").__name__),
    ]
    cap_by_id = {item["id"]: item for item in capabilities}
    core_importable = cap_by_id["smiles_parsing"]["importable"]
    security_blocked = any(item["security_blocked"] for item in capabilities)
    executable = any(item["executable"] for item in capabilities)
    status = (
        "blocked_by_application_control" if security_blocked
        else "partially_available" if executable
        else "native_import_unavailable"
    )
    return {
        "installed": True,
        "importable": core_importable,
        "executable": executable,
        "security_blocked": security_blocked,
        "scientifically_verified": False,
        "scientific_validation": "not_assessed",
        "status": status,
        "version": installed_version,
        "package": "rdkit",
        "capabilities": capabilities,
        "limitations": "Capability probes use small ethanol examples and only establish that these specific local operations loaded and ran. They do not validate scientific suitability or model accuracy.",
    }


def probe_rdkit_capabilities() -> dict:
    """Return a process-cached runtime snapshot; restart after environment changes."""
    return deepcopy(_probe_rdkit_capabilities_cached())


def require_rdkit_capabilities(*capability_ids: str, requires_numpy: bool = False) -> None:
    """Reject dependent jobs before queueing when required native operations cannot run."""
    runtime = probe_rdkit_capabilities()
    by_id = {item["id"]: item for item in runtime.get("capabilities", [])}
    missing = [by_id.get(name) for name in capability_ids if not by_id.get(name, {}).get("executable")]
    numpy_detail = None
    if requires_numpy:
        try:
            import_module("numpy")
        except Exception as exc:
            numpy_detail = f"NumPy could not be imported: {type(exc).__name__}."
    if not runtime.get("installed") or missing or numpy_detail:
        blocked = any(item and item.get("security_blocked") for item in missing)
        detail = next((item.get("detail") for item in missing if item and item.get("security_blocked")), None)
        message = detail or numpy_detail or (
            "RDKit is not installed in the active backend environment."
            if not runtime.get("installed")
            else "Required RDKit native operations did not pass their bounded runtime checks."
        )
        raise HTTPException(
            status_code=503,
            detail={
                "status": "security_blocked" if blocked else "runtime_unavailable",
                "message": message,
                "required_capabilities": list(capability_ids),
                "scientifically_verified": False,
                "scientific_validation": "not_assessed",
            },
        )
