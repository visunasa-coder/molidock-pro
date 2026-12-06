"""Integration checks for the configured local SMILES-to-PDBQT preparation path."""

from pathlib import Path

from rdkit import Chem

from app.config import get_settings
from app.services.docking import DockingPipeline, parse_atoms, validate_ligand_pdbqt


def test_smiles_preparation_preserves_stereo_and_emits_charged_3d_pdbqt(tmp_path: Path) -> None:
    smiles = "C[C@H](O)c1ccccc1"
    source = tmp_path / "chiral-ligand.smi"
    source.write_text(f"{smiles}\n", encoding="utf-8")
    prepared = tmp_path / "prepared"
    prepared.mkdir()
    warnings: list[str] = []

    pipeline = DockingPipeline(get_settings())
    output = pipeline._prepare_ligand(source, prepared, warnings)

    validate_ligand_pdbqt(output)
    heavy_atoms = parse_atoms(output)
    assert len(heavy_atoms) == Chem.MolFromSmiles(smiles).GetNumHeavyAtoms()
    assert any(atom.partial_charge is not None and abs(atom.partial_charge) > 1e-8 for atom in heavy_atoms)
    assert max(atom.x for atom in heavy_atoms) - min(atom.x for atom in heavy_atoms) > 0.01
    assert pipeline._ligand_preparation_provenance["validation"]["stereochemistry_round_trip"] is True
    assert pipeline._ligand_preparation_provenance["parameters"]["charge_model"] == "Gasteiger-Marsili"
    assert pipeline._ligand_preparation_provenance["software"]["openbabel"].startswith("Open Babel 3.1.1")
    assert "not performed" in warnings[0]
