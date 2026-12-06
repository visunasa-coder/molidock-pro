import pytest
from fastapi import HTTPException

from app.services.chemistry import _rdkit, calculate_chemistry_descriptors, similarity_search, substructure_search


@pytest.fixture(autouse=True)
def rdkit_required():
    try:
        _rdkit()
    except HTTPException as exc:
        pytest.skip(f"RDKit cannot load in this runtime: {exc}")


def test_ethanol_descriptors_match_reference_values():
    result = calculate_chemistry_descriptors("CCO")
    assert result["molecular_formula"] == "C2H6O"
    assert result["heavy_atom_count"] == 3
    assert result["molecular_weight_g_mol"] == pytest.approx(46.069, abs=0.01)
    assert result["h_bond_donors"] == 1
    assert result["h_bond_acceptors"] == 1
    assert result["method"]["software"] == "RDKit"


def test_morgan_tanimoto_search_is_self_similar_and_ranked():
    result = similarity_search(
        "CCO",
        [
            {"name": "water", "smiles": "O"},
            {"name": "ethanol", "smiles": "CCO"},
        ],
    )
    assert result["hits"][0]["name"] == "ethanol"
    assert result["hits"][0]["tanimoto"] == 1.0
    assert result["fingerprint"] == {"type": "Morgan bit vector", "radius": 2, "size": 2048}


def test_smarts_substructure_search_matches_alcohol():
    result = substructure_search("[OX2H]", [{"name": "ethanol", "smiles": "CCO"}, {"name": "ethene", "smiles": "C=C"}])
    assert [hit["name"] for hit in result["matches"]] == ["ethanol"]


def test_invalid_smiles_and_smarts_fail_with_client_error():
    with pytest.raises(HTTPException) as smiles_error:
        calculate_chemistry_descriptors("not smiles ???")
    assert smiles_error.value.status_code == 400

    with pytest.raises(HTTPException) as smarts_error:
        substructure_search("[", [{"name": "ethanol", "smiles": "CCO"}])
    assert smarts_error.value.status_code == 400


@pytest.mark.parametrize("smiles", ["", " ", None, 123])
def test_descriptor_service_rejects_missing_or_non_string_smiles(smiles):
    with pytest.raises(HTTPException) as error:
        calculate_chemistry_descriptors(smiles)

    assert error.value.status_code == 422


def test_descriptor_service_rejects_overlong_smiles_before_rdkit():
    with pytest.raises(HTTPException) as error:
        calculate_chemistry_descriptors("C" * 4001)

    assert error.value.status_code == 422


def test_similarity_search_rejects_overlong_compound_smiles():
    with pytest.raises(HTTPException) as error:
        similarity_search("CCO", [{"name": "oversized", "smiles": "C" * 4001}])

    assert error.value.status_code == 422


def test_substructure_search_rejects_empty_smiles_and_overlong_query():
    with pytest.raises(HTTPException) as empty_error:
        substructure_search("[OX2H]", [{"name": "empty", "smiles": " "}])
    assert empty_error.value.status_code == 422

    with pytest.raises(HTTPException) as long_error:
        substructure_search("[" * 4001, [{"name": "ethanol", "smiles": "CCO"}])
    assert long_error.value.status_code == 422
