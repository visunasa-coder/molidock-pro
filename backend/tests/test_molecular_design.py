import math
import re
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.services.chemistry import _rdkit
from app.services.molecular_design import analyze_molecule


@pytest.fixture(autouse=True)
def rdkit_required():
    try:
        _rdkit()
    except HTTPException as exc:
        pytest.skip(f"RDKit cannot load in this runtime: {exc}")


def test_molecular_design_returns_scaffold_fragments_and_stereo():
    result = analyze_molecule("C[C@H](O)c1ccccc1.[Na+]", conformer_count=0)

    assert result["valid"] is True
    assert result["canonical_smiles"]
    if result["scaffold"]["available"]:
        assert result["scaffold"]["murcko_smiles"] == "c1ccccc1"
    else:
        assert result["scaffold"]["murcko_smiles"] is None
    assert len(result["fragments"]) == 2
    assert result["stereochemistry"] == [{"atom_index": 1, "assignment": "S"}]
    assert result["descriptors"]["lipinski_rule_of_five"]["violations"] >= 0
    assert result["method"]["software"] == "RDKit"
    assert result["conformers"] == []


@pytest.mark.parametrize("name, expected_formula, minimum_stereocenters", [
    ("Indinavir", "C36H47N5O4", 4),
    ("Aspirin", "C9H8O4", 0),
    ("Caffeine", "C8H10N4O2", 0),
])
def test_builtin_chemical_presets_match_recorded_identity(name, expected_formula, minimum_stereocenters):
    source = (Path(__file__).resolve().parents[2] / "frontend/src/MolecularDesignWorkspace.jsx").read_text(encoding="utf-8")
    records = re.findall(r'\{ name: "([^"]+)", smiles: "([^"]+)", source: "([^"]+)", url:', source)
    by_name = {record[0]: record[1:] for record in records}
    assert name in by_name
    smiles, source_id = by_name[name]
    assert source_id.startswith("PubChem CID ")
    result = analyze_molecule(smiles, conformer_count=0)
    assert result["descriptors"]["formula"] == expected_formula
    assert result["canonical_smiles"]
    assert len(result["stereochemistry"]) >= minimum_stereocenters
    if name == "Indinavir":
        assert result["descriptors"]["molecular_weight_g_mol"] == pytest.approx(613.80, abs=0.02)


def test_conformer_generation_is_seeded_bounded_and_has_real_coordinates():
    first = analyze_molecule("CCO", conformer_count=2, seed=7)
    second = analyze_molecule("CCO", conformer_count=2, seed=7)

    assert first["descriptors"]["formula"] == second["descriptors"]["formula"] == "C2H6O"
    assert first["method"]["conformer_availability"] == second["method"]["conformer_availability"]
    if first["method"]["conformer_availability"] == "unavailable":
        assert first["conformers"] == second["conformers"] == []
        return

    # RMS pruning may legitimately retain fewer than requested conformers for
    # small molecules such as ethanol. Require at least one real conformer and
    # retain the upper bound, deterministic seed behavior, and coordinate checks.
    assert 1 <= len(first["conformers"]) <= 2
    assert first["conformers"] == second["conformers"]
    for conformer in first["conformers"]:
        coordinates = conformer["coordinates_heavy_atoms_angstrom"]
        assert len(coordinates) == 3
        assert all(math.isfinite(value) for point in coordinates for value in point)
        assert conformer["force_field"] in {"MMFF94", "UFF"}
        assert conformer["energy_kcal_mol"] is not None


def test_structural_alert_is_explicitly_a_heuristic():
    result = analyze_molecule("CC(=O)C", conformer_count=0)
    assert result["structural_alerts"] == []
    aldehyde = analyze_molecule("CC=O", conformer_count=0)
    assert any(item["id"] == "aldehyde" for item in aldehyde["structural_alerts"])
    assert "heuristic" in aldehyde["structural_alerts"][0]["method"]


@pytest.mark.parametrize("kwargs", [{"conformer_count": 9}, {"conformer_count": -1}, {"seed": 0}])
def test_molecular_design_rejects_unbounded_or_invalid_settings(kwargs):
    with pytest.raises(HTTPException) as error:
        analyze_molecule("CCO", **kwargs)
    assert error.value.status_code == 422


def test_molecular_design_rejects_invalid_and_oversized_molecules():
    with pytest.raises(HTTPException) as invalid:
        analyze_molecule("not valid smiles")
    assert invalid.value.status_code == 400
    with pytest.raises(HTTPException) as oversized:
        analyze_molecule("C" * 121, conformer_count=0)
    assert oversized.value.status_code == 422
