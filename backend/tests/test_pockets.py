import itertools

import pytest
from pydantic import ValidationError

from app.routers.pockets import PocketDetectionRequest, detect_pockets
from app.services.pockets import PocketInputError, detect_pocket_candidates, parse_receptor_atoms


def _pdb_atom(serial: int, xyz: tuple[float, float, float], residue_number: int) -> str:
    x, y, z = xyz
    return (
        f"ATOM  {serial:5d}  CA  ALA A{residue_number:4d}    "
        f"{x:8.3f}{y:8.3f}{z:8.3f}{1.00:6.2f}{20.00:6.2f}          C \n"
    )


def _hollow_shell() -> str:
    positions = set(itertools.product((-4.0, 4.0), repeat=3))
    positions.update({(-4.0, 0.0, 0.0), (4.0, 0.0, 0.0), (0.0, -4.0, 0.0),
                      (0.0, 4.0, 0.0), (0.0, 0.0, -4.0), (0.0, 0.0, 4.0)})
    return "".join(_pdb_atom(i + 1, xyz, i + 1) for i, xyz in enumerate(sorted(positions)))


def test_pocket_heuristic_finds_enclosed_geometric_void_and_reports_method():
    result = detect_pocket_candidates(_hollow_shell(), grid_spacing=2.0)

    assert result["atom_count"] == 14
    assert result["candidates"]
    central = min(result["candidates"], key=lambda item: sum(value * value for value in item["center_angstrom"]))
    assert central["center_angstrom"] == [0.0, 0.0, 0.0]
    assert central["directional_coverage"] > 0.2
    assert central["surrounding_heavy_atoms"] == 14
    assert central["nearby_residues"]
    assert all(12.0 <= value <= 30.0 for value in central["estimated_box_angstrom"])
    assert result["method"]["classification"] == "unvalidated geometric candidate ranking"
    assert "not experimentally verified" in result["method"]["limitations"]


def test_parser_excludes_water_and_hydrogen_and_rejects_malformed_coordinates():
    structure = _hollow_shell() + "HETATM   20  O   HOH A  20      10.000  10.000  10.000  1.00 20.00           O  \n"
    assert len(parse_receptor_atoms(structure)) == 14
    malformed = _hollow_shell() + "ATOM     99  CA  ALA A  99      bad     0.000   0.000  1.00 20.00           C  \n"
    with pytest.raises(PocketInputError, match="Invalid atom coordinates"):
        parse_receptor_atoms(malformed)


@pytest.mark.parametrize("kwargs, message", [
    ({"grid_spacing": 0.5}, "Grid spacing"),
    ({"max_candidates": 100}, "Candidate limit"),
    ({"min_separation": 1}, "Candidate separation"),
])
def test_search_parameters_are_bounded_before_calculation(kwargs, message):
    with pytest.raises(PocketInputError, match=message):
        detect_pocket_candidates(_hollow_shell(), **kwargs)


def test_excessive_coordinate_extent_is_rejected():
    structure = _pdb_atom(1, (0.0, 0.0, 0.0), 1) + _pdb_atom(2, (150.0, 0.0, 0.0), 2) + _hollow_shell()
    with pytest.raises(PocketInputError, match="Coordinate extent"):
        detect_pocket_candidates(structure)


def test_request_schema_limits_and_endpoint_output():
    with pytest.raises(ValidationError):
        PocketDetectionRequest(structure_text="", grid_spacing_angstrom=2.5)

    response = detect_pockets(PocketDetectionRequest(structure_text=_hollow_shell()), _user=object())
    assert response["candidates"][0]["rank"] == 1
    assert response["grid_spacing_angstrom"] == 2.5
