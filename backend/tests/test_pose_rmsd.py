from pathlib import Path

import pytest

from app.services.pose_rmsd import RMSDCalculationError, calculate_receptor_frame_rmsd


def _ethane_reference() -> bytes:
    return (
        "Ethane reference\n  MoliDock test\n\n"
        "  2  1  0  0  0  0            999 V2000\n"
        "    0.0000    0.0000    0.0000 C   0  0\n"
        "    1.5000    0.0000    0.0000 C   0  0\n"
        "  1  2  1  0\nM  END\n"
    ).encode("utf-8")


def _pdbqt_atom(serial: int, name: str, x: float, element_type: str = "C") -> str:
    # Fixed PDBQT coordinate/charge/type columns compatible with the Vina output parser.
    prefix = f"ATOM  {serial:5d}  {name:<3s} LIG A   1".ljust(30)
    coordinates = "".join(f"{value:8.3f}" for value in (x, 0.0, 0.0))
    return prefix + coordinates + f"  0.00  0.00    +0.000 {element_type} "


def _write_ligand_pair(tmp_path: Path, pose_x: tuple[float, float]):
    ligand = tmp_path / "ligand.pdbqt"
    pose = tmp_path / "pose.pdbqt"
    ligand.write_text("\n".join([_pdbqt_atom(1, "C1", 0.0), _pdbqt_atom(2, "C2", 1.5)]) + "\n", encoding="utf-8")
    pose.write_text("\n".join([_pdbqt_atom(1, "C1", pose_x[0]), _pdbqt_atom(2, "C2", pose_x[1])]) + "\n", encoding="utf-8")
    return ligand, pose


def test_rmsd_preserves_receptor_frame_without_superposition(tmp_path):
    ligand, pose = _write_ligand_pair(tmp_path, (10.0, 11.5))

    result = calculate_receptor_frame_rmsd(
        _ethane_reference(), ligand, pose, assert_same_atom_order=True
    )

    assert result["rmsd_angstrom"] == 10.0
    assert result["coordinate_frame"] == "receptor frame preserved; no rigid-body fitting"


def test_rmsd_uses_reference_graph_symmetry_for_atom_correspondence(tmp_path):
    ligand, pose = _write_ligand_pair(tmp_path, (1.5, 0.0))

    result = calculate_receptor_frame_rmsd(
        _ethane_reference(), ligand, pose, assert_same_atom_order=True
    )

    assert result["rmsd_angstrom"] == 0.0
    assert result["mapping_count"] >= 2
    assert "automorphism" in result["mapping_method"]


def test_rmsd_rejects_unconfirmed_or_mismatched_atom_order(tmp_path):
    ligand, pose = _write_ligand_pair(tmp_path, (0.0, 1.5))
    anchored = calculate_receptor_frame_rmsd(_ethane_reference(), ligand, pose, assert_same_atom_order=False)
    assert anchored["rmsd_angstrom"] == 0.0
    assert anchored["mapping_method"].startswith("unique coordinate-anchored")

    ligand.write_text("\n".join([_pdbqt_atom(1, "O1", 0.0, "OA"), _pdbqt_atom(2, "C2", 1.5)]) + "\n", encoding="utf-8")
    with pytest.raises(RMSDCalculationError):
        calculate_receptor_frame_rmsd(
            _ethane_reference(), ligand, pose, assert_same_atom_order=True
        )


def test_rmsd_rejects_pose_atom_name_or_count_mismatch(tmp_path):
    ligand, pose = _write_ligand_pair(tmp_path, (0.0, 1.5))
    pose.write_text(_pdbqt_atom(1, "C1", 0.0) + "\n", encoding="utf-8")
    with pytest.raises(RMSDCalculationError, match="counts differ"):
        calculate_receptor_frame_rmsd(
            _ethane_reference(), ligand, pose, assert_same_atom_order=True
        )


def test_coordinate_anchor_maps_shuffled_input_order(tmp_path):
    ligand = tmp_path / "ligand.pdbqt"
    pose = tmp_path / "pose.pdbqt"
    ligand.write_text("\n".join([_pdbqt_atom(1, "C2", 1.5), _pdbqt_atom(2, "C1", 0.0)]) + "\n", encoding="utf-8")
    pose.write_text(ligand.read_text(encoding="utf-8"), encoding="utf-8")
    result = calculate_receptor_frame_rmsd(
        _ethane_reference(), ligand, pose, assert_same_atom_order=False
    )
    assert result["rmsd_angstrom"] == 0.0
    assert result["mapping_method"].startswith("unique coordinate-anchored")


def test_coordinate_anchor_fails_closed_on_ambiguous_or_nonmatching_atoms(tmp_path):
    ligand = tmp_path / "ligand.pdbqt"
    pose = tmp_path / "pose.pdbqt"
    ligand.write_text("\n".join([_pdbqt_atom(1, "C1", 0.0), _pdbqt_atom(2, "C2", 0.0)]) + "\n", encoding="utf-8")
    pose.write_text(ligand.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(RMSDCalculationError, match="not bijective"):
        calculate_receptor_frame_rmsd(_ethane_reference(), ligand, pose, assert_same_atom_order=False)

    ligand.write_text("\n".join([_pdbqt_atom(1, "C1", 20.0), _pdbqt_atom(2, "C2", 21.5)]) + "\n", encoding="utf-8")
    pose.write_text(ligand.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(RMSDCalculationError, match="Coordinate-anchored mapping"):
        calculate_receptor_frame_rmsd(_ethane_reference(), ligand, pose, assert_same_atom_order=False)
