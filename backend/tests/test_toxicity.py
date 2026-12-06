import pytest
from fastapi import HTTPException

from app.services import toxicity
from app.services.descriptors import calculate_descriptors


def test_toxicity_output_identifies_heuristic_and_thresholds(monkeypatch) -> None:
    monkeypatch.setattr(
        toxicity,
        "calculate_descriptors",
        lambda _smiles: {
            "MolecularWeight": 510,
            "LogP": 5.4,
            "TPSA": 80,
            "HBD": 1,
            "HBA": 2,
            "RotatableBonds": 4,
        },
    )
    result = toxicity.predict_toxicity("CCO")
    assert result["ToxicityScore"] == 4
    assert result["DescriptorThresholdFlagCount"] == 4
    assert result["DescriptorThresholdFlagLevel"] == "several_threshold_flags"
    assert result["RiskLevel"] == "Not assessed"
    assert "only the count of crossed descriptor thresholds" in result["CompatibilityNotes"]["ToxicityScore"]
    assert result["PredictionType"] == "descriptor_threshold_heuristic"
    assert result["Thresholds"]["molecular_weight_g_mol"] == "> 500"
    assert "not a trained or validated toxicity model" in result["Limitations"][0]


def test_toxicity_real_rdkit_path_works_without_descriptor_aggregator() -> None:
    descriptors = calculate_descriptors("CCO")
    result = toxicity.predict_toxicity("CCO")

    assert descriptors["MolecularWeight"] == pytest.approx(46.07, abs=0.01)
    assert descriptors["RingCount"] == 0
    assert descriptors["FractionCSP3"] == 1.0
    assert result["RiskLevel"] == "Not assessed"
    assert result["DescriptorThresholdFlagCount"] == 0


@pytest.mark.parametrize("smiles", ["", " ", "C" * 4001])
def test_descriptor_service_rejects_empty_or_oversized_smiles(smiles: str) -> None:
    with pytest.raises(HTTPException) as error:
        calculate_descriptors(smiles)

    assert error.value.status_code == 422
