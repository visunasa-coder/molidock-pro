from pathlib import Path

import pytest

from app.services.pdbqt import (
    PDBQTValidationError,
    validate_ligand_pdbqt,
    validate_ligand_pdbqt_text,
    validate_receptor_pdbqt,
)


ATOM_LINE = "ATOM      1  C1  LIG A   1       0.000   0.000   0.000  0.00  0.00     0.000 C"


def write_pdbqt(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_receptor_pdbqt_rejects_root(tmp_path: Path) -> None:
    receptor = write_pdbqt(
        tmp_path / "receptor.pdbqt",
        ["ROOT", ATOM_LINE, "ENDROOT", "TORSDOF 0"],
    )

    with pytest.raises(PDBQTValidationError, match=r"tag ROOT at line 1"):
        validate_receptor_pdbqt(receptor)


def test_valid_ligand_pdbqt(tmp_path: Path) -> None:
    ligand = write_pdbqt(
        tmp_path / "ligand.pdbqt",
        ["ROOT", ATOM_LINE, "ENDROOT", "TORSDOF 0"],
    )

    validate_ligand_pdbqt(ligand)


def test_bounded_ligand_pdbqt_text_validation():
    validate_ligand_pdbqt_text("ROOT\n" + ATOM_LINE + "\nENDROOT\nTORSDOF 0")
    with pytest.raises(PDBQTValidationError, match="missing required"):
        validate_ligand_pdbqt_text(ATOM_LINE)
    with pytest.raises(PDBQTValidationError, match="input limit"):
        validate_ligand_pdbqt_text("x" * 10, maximum_characters=5)


def test_ligand_pdbqt_rejects_non_spatial_multi_atom_coordinates(tmp_path: Path) -> None:
    atom_one = ATOM_LINE
    atom_two = ATOM_LINE.replace("ATOM      1", "ATOM      2").replace("  C1 ", "  C2 ")
    ligand = write_pdbqt(tmp_path / "collapsed.pdbqt", ["ROOT", atom_one, atom_two, "ENDROOT", "TORSDOF 0"])

    with pytest.raises(PDBQTValidationError, match="no spatial spread"):
        validate_ligand_pdbqt(ligand)


def test_ligand_pdbqt_accepts_openbabel_rows_without_chain_column(tmp_path: Path) -> None:
    ligand = write_pdbqt(
        tmp_path / "openbabel.pdbqt",
        [
            "ROOT",
            "ATOM      1  C   UNL     1       0.000   0.000   0.000  0.00  0.00    +0.000 C ",
            "ATOM      2  C   UNL     1       1.500   0.000   0.000  0.00  0.00    +0.000 C ",
            "ATOM      3  O   UNL     1       3.000   0.000   0.000  0.00  0.00    +0.000 OA",
            "ENDROOT",
            "TORSDOF 0",
        ],
    )

    validate_ligand_pdbqt(ligand)
