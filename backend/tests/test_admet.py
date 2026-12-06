import pytest
from fastapi import HTTPException

from app.services.admet import predict_admet


def test_ethanol_admet_descriptor_signals_are_transparent_and_reference_checked():
    result = predict_admet("CCO")

    assert result.molecular_weight == pytest.approx(46.069, abs=0.01)
    assert result.h_bond_donors == 1
    assert result.h_bond_acceptors == 1
    assert result.lipinski_violations == 0
    assert result.oral_druglikeness_signal == "strong"
    assert result.method.startswith("RDKit molecular descriptors")
    assert result.software_version
    assert result.thresholds["lipinski_molecular_weight_max_g_mol"] == 500
    assert "not a clinical or toxicology conclusion" in result.notes[0]


def test_invalid_admet_smiles_is_rejected():
    with pytest.raises(HTTPException) as error:
        predict_admet("not smiles ???")

    assert error.value.status_code == 400


@pytest.mark.parametrize("smiles", ["", " " ])
def test_empty_admet_smiles_is_rejected_before_rdkit(smiles):
    with pytest.raises(HTTPException) as error:
        predict_admet(smiles)

    assert error.value.status_code == 422


def test_overlong_admet_smiles_is_rejected_before_rdkit():
    with pytest.raises(HTTPException) as error:
        predict_admet("C" * 4001)

    assert error.value.status_code == 422
