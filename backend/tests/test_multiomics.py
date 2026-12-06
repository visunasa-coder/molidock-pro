import math

import pytest
from fastapi import HTTPException

from app.services import multiomics


def _layers():
    return [
        {
            "modality": "transcriptomics",
            "sample_ids": ["S1", "S2", "S3", "S4"],
            "feature_ids": ["G1", "G2", "G3"],
            "values": [[1, 3, 5], [2, 3, 5], [7, 3, 5], [8, 3, 5]],
        },
        {
            "modality": "proteomics",
            "sample_ids": ["S4", "S2", "S1", "S3"],
            "feature_ids": ["P1", "P2"],
            "values": [[9, 2], [4, 2], [3, 2], [8, 2]],
        },
    ]


def test_processed_layers_align_samples_normalize_and_report_real_pca(monkeypatch):
    monkeypatch.setattr("app.services.resource_manager.require_admission", lambda *args, **kwargs: {
        "admitted": True, "memory_limit_bytes": 64 * 1024 * 1024,
    }, raising=False)
    result = multiomics.integrate_processed_omics(_layers())

    assert result["matched_sample_ids"] == ["S1", "S2", "S3", "S4"]
    assert [layer["modality"] for layer in result["layers"]] == ["transcriptomics", "proteomics"]
    assert result["layers"][0]["zero_variance_feature_count"] == 2
    assert result["layers"][0]["pca"]["components"]
    assert result["cross_layer_correlations"][0]["pearson_r_of_mean_feature_z_scores"] == pytest.approx(1.0, abs=0.001)
    assert "do not establish causation" in result["limitations"]


def test_processed_multiomics_rejects_unmatched_samples_and_duplicate_modalities():
    layers = _layers()
    layers[1]["sample_ids"] = ["S5", "S6", "S7", "S8"]
    with pytest.raises(HTTPException) as unmatched:
        multiomics.integrate_processed_omics(layers)
    assert unmatched.value.status_code == 422

    layers = _layers()
    layers[1]["modality"] = "transcriptomics"
    with pytest.raises(HTTPException) as duplicate:
        multiomics.integrate_processed_omics(layers)
    assert duplicate.value.status_code == 422


def test_processed_multiomics_rejects_nonfinite_values_and_resource_denial(monkeypatch):
    layers = _layers()
    layers[0]["values"][0][0] = math.nan
    with pytest.raises(HTTPException) as invalid:
        multiomics.integrate_processed_omics(layers)
    assert invalid.value.status_code == 422

    layers = _layers()
    monkeypatch.setattr("app.services.resource_manager.require_admission", lambda *args, **kwargs: {
        "admitted": False, "reason": "insufficient_available_ram",
    }, raising=False)
    with pytest.raises(HTTPException) as rejected:
        multiomics.integrate_processed_omics(layers)
    assert rejected.value.status_code == 503
