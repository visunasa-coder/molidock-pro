from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from app.services import converter
from app.services import storage_reservations
from app.services.pdbqt import PDBQTValidationError


ATOM_ONE = "ATOM      1  C1  LIG A   1       0.000   0.000   0.000  0.00  0.00     0.000 C"
ATOM_TWO = "ATOM      2  C2  LIG A   1       1.000   0.000   0.000  0.00  0.00     0.000 C"


def mock_obabel(monkeypatch, atom_lines: list[str]):
    monkeypatch.setattr(converter, "obabel_command", lambda: ["obabel"])

    def run(command, **_kwargs):
        output_path = Path(command[command.index("-O") + 1])
        output_path.write_text("\n".join(["ROOT", *atom_lines, "ENDROOT", "TORSDOF 0"]) + "\n")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(converter.subprocess, "run", run)


def test_sdf_conversion_validates_output_even_when_converter_exits_successfully(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "ligand.sdf"
    source.write_text("input fixture")
    mock_obabel(monkeypatch, [ATOM_ONE, ATOM_ONE.replace("ATOM      1", "ATOM      2")])

    with pytest.raises(PDBQTValidationError, match="no spatial spread"):
        converter.sdf_to_pdbqt(str(source))


def test_sdf_conversion_accepts_spatial_ligand_output(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "ligand.sdf"
    source.write_text("input fixture")
    mock_obabel(monkeypatch, [ATOM_ONE, ATOM_TWO])

    result = converter.sdf_to_pdbqt(str(source))
    assert result == str(tmp_path / "ligand.pdbqt")


def test_managed_openbabel_conversion_reserves_storage_and_publishes_atomically(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "ligand.sdf"
    source.write_text("input fixture")
    settings = SimpleNamespace(storage_dir=tmp_path, database_url=None, converter_timeout_seconds=5, obabel_binary="obabel")
    monkeypatch.setattr(converter, "get_settings", lambda: settings)
    mock_obabel(monkeypatch, [ATOM_ONE, ATOM_TWO])
    observed = []
    monkeypatch.setattr(storage_reservations, "require_storage_capacity", lambda *args, **kwargs: observed.append((args, kwargs)) or {"admitted": True})

    output = Path(converter.sdf_to_pdbqt(str(source)))

    assert output.is_file()
    assert observed[0][0][0] == tmp_path.resolve()
    assert observed[0][0][1] >= source.stat().st_size * 2
    assert not list(tmp_path.glob("*.part.pdbqt"))
    assert not list(tmp_path.glob(".*.part.pdbqt"))


@pytest.mark.parametrize("conversion", ["sdf_to_pdbqt", "pdb_to_pdbqt"])
def test_openbabel_conversion_has_a_bounded_runtime(tmp_path: Path, monkeypatch, conversion: str) -> None:
    source = tmp_path / ("ligand.sdf" if conversion == "sdf_to_pdbqt" else "protein.pdb")
    source.write_text("input fixture", encoding="utf-8")
    monkeypatch.setattr(
        converter,
        "get_settings",
        lambda: SimpleNamespace(obabel_binary="obabel", converter_timeout_seconds=2),
    )
    observed = {}

    def time_out(command, **kwargs):
        observed["command"] = command
        observed["timeout"] = kwargs["timeout"]
        raise converter.subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(converter.subprocess, "run", time_out)
    with pytest.raises(RuntimeError, match="Open Babel conversion exceeded 2 seconds"):
        getattr(converter, conversion)(str(source))
    assert observed["timeout"] == 2


@pytest.mark.parametrize(
    ("conversion", "expected"),
    [
        ("sdf_to_pdbqt", "valid ligand PDBQT"),
        ("pdb_to_pdbqt", "valid receptor PDBQT"),
    ],
)
def test_openbabel_failure_does_not_return_raw_stderr(tmp_path: Path, monkeypatch, conversion, expected) -> None:
    source = tmp_path / ("ligand.sdf" if conversion == "sdf_to_pdbqt" else "protein.pdb")
    source.write_text("input fixture", encoding="utf-8")
    monkeypatch.setattr(converter, "obabel_command", lambda: ["obabel"])
    monkeypatch.setattr(
        converter.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=1,
            stderr="C:/private/server/path contains sensitive diagnostics",
        ),
    )

    with pytest.raises(RuntimeError, match=expected) as error:
        getattr(converter, conversion)(str(source))
    assert "C:/private/server/path" not in str(error.value)


def test_installed_openbabel_converts_reference_ethanol_sdf_to_valid_pdbqt(tmp_path: Path) -> None:
    obabel = shutil.which("obabel")
    if obabel is None:
        pytest.skip("Open Babel executable is unavailable")

    source = tmp_path / "ethanol.sdf"
    source.write_text(
        """ethanol
MoliDock reference fixture

  3  2  0  0  0  0  0  0  0  0999 V2000
    0.0000    0.0000    0.0000 C   0  0  0  0  0  0  0  0  0  0  0  0
    1.5000    0.0000    0.0000 C   0  0  0  0  0  0  0  0  0  0  0  0
    3.0000    0.0000    0.0000 O   0  0  0  0  0  0  0  0  0  0  0  0
  1  2  1  0  0  0  0
  2  3  1  0  0  0  0
M  END
$$$$
""",
        encoding="ascii",
    )

    output = Path(converter.sdf_to_pdbqt(str(source)))
    converter.validate_ligand_pdbqt(output)
    atom_records = [
        line for line in output.read_text(encoding="utf-8").splitlines()
        if line.startswith(("ATOM", "HETATM"))
    ]
    assert len(atom_records) >= 3


def test_installed_openbabel_converts_glycine_backbone_pdb_to_receptor_pdbqt(tmp_path: Path) -> None:
    if shutil.which("obabel") is None:
        pytest.skip("Open Babel executable is unavailable")

    source = tmp_path / "glycine.pdb"
    source.write_text(
        """HEADER    GLYCINE BACKBONE CONVERSION FIXTURE
ATOM      1  N   GLY A   1       0.000   0.000   0.000  1.00 20.00           N
ATOM      2  CA  GLY A   1       1.450   0.000   0.000  1.00 20.00           C
ATOM      3  C   GLY A   1       2.000   1.400   0.000  1.00 20.00           C
ATOM      4  O   GLY A   1       1.200   2.300   0.000  1.00 20.00           O
TER
END
""",
        encoding="ascii",
    )

    output = Path(converter.pdb_to_pdbqt(str(source)))
    converter.validate_receptor_pdbqt(output)
    atom_records = [
        line for line in output.read_text(encoding="utf-8").splitlines()
        if line.startswith(("ATOM", "HETATM"))
    ]
    assert len(atom_records) >= 4
