"""Bounded exploratory integration of researcher-supplied processed omics matrices."""

from __future__ import annotations

import math

from fastapi import HTTPException

MAX_LAYERS = 6
MAX_SAMPLES = 40
MAX_FEATURES = 300
MAX_TOTAL_CELLS = 50_000
ALLOWED_MODALITIES = {
    "genomics", "transcriptomics", "proteomics", "metabolomics", "epigenomics",
    "lipidomics", "phosphoproteomics", "single_cell", "spatial_omics",
}


def _pearson(left: list[float], right: list[float]) -> float | None:
    if len(left) != len(right) or len(left) < 3:
        return None
    left_mean = sum(left) / len(left)
    right_mean = sum(right) / len(right)
    numerator = sum((a - left_mean) * (b - right_mean) for a, b in zip(left, right))
    left_ss = sum((a - left_mean) ** 2 for a in left)
    right_ss = sum((b - right_mean) ** 2 for b in right)
    denominator = math.sqrt(left_ss * right_ss)
    return numerator / denominator if denominator > 0 else None


def _layer_result(modality: str, sample_ids: list[str], feature_ids: list[str], values: list[list[float]], np) -> tuple[dict, list[float]]:
    matrix = np.asarray(values, dtype=np.float64)
    if matrix.shape != (len(sample_ids), len(feature_ids)):
        raise HTTPException(status_code=422, detail=f"{modality}: values must have one row per sample and one column per feature.")
    if not np.isfinite(matrix).all():
        raise HTTPException(status_code=422, detail=f"{modality}: values must be finite; resolve missing values before integration.")

    means = matrix.mean(axis=0)
    standard_deviations = matrix.std(axis=0, ddof=1)
    nonzero = standard_deviations > 0
    normalized = np.zeros_like(matrix)
    normalized[:, nonzero] = (matrix[:, nonzero] - means[nonzero]) / standard_deviations[nonzero]
    sample_scores = normalized.mean(axis=1).tolist()
    variable_indices = sorted(range(len(feature_ids)), key=lambda i: (-float(standard_deviations[i]), feature_ids[i]))[:10]

    gram = normalized @ normalized.T / max(1, len(sample_ids) - 1)
    eigenvalues, eigenvectors = np.linalg.eigh(gram)
    order = np.argsort(eigenvalues)[::-1]
    eigenvalues = np.maximum(eigenvalues[order], 0.0)
    eigenvectors = eigenvectors[:, order]
    total_variance = float(eigenvalues.sum())
    component_count = min(3, len(sample_ids) - 1, len(feature_ids))
    components = []
    for component_index in range(component_count):
        eigenvalue = float(eigenvalues[component_index])
        vector = eigenvectors[:, component_index].copy()
        scores = vector * math.sqrt(eigenvalue * max(1, len(sample_ids) - 1))
        pivot = int(np.argmax(np.abs(scores)))
        if scores[pivot] < 0:
            scores = -scores
            vector = -vector
        score_scale = math.sqrt(eigenvalue * max(1, len(sample_ids) - 1))
        if score_scale > 0:
            loadings = normalized.T @ vector
            loadings = loadings / math.sqrt(max(1, len(sample_ids) - 1))
        else:
            loadings = np.zeros(len(feature_ids), dtype=np.float64)
        loading_order = sorted(range(len(feature_ids)), key=lambda i: (-abs(float(loadings[i])), feature_ids[i]))[:8]
        components.append({
            "component": component_index + 1,
            "eigenvalue": round(eigenvalue, 8),
            "explained_variance_percent": round(100 * eigenvalue / total_variance, 4) if total_variance > 0 else 0.0,
            "sample_scores": [{"sample_id": sample_ids[i], "score": round(float(scores[i]), 6)} for i in range(len(sample_ids))],
            "leading_feature_loadings": [{"feature_id": feature_ids[i], "loading": round(float(loadings[i]), 6)} for i in loading_order],
        })

    return ({
        "modality": modality,
        "sample_count": len(sample_ids),
        "feature_count": len(feature_ids),
        "normalization": "Feature-wise sample z-score using sample standard deviation; zero-variance features set to zero.",
        "zero_variance_feature_count": int((~nonzero).sum()),
        "top_variable_features": [{"feature_id": feature_ids[i], "sample_standard_deviation": round(float(standard_deviations[i]), 8)} for i in variable_indices],
        "pca": {"method": "Eigen decomposition of sample Gram matrix", "components": components},
    }, sample_scores)


def integrate_processed_omics(layers: list[dict]) -> dict:
    if not isinstance(layers, list) or not 2 <= len(layers) <= MAX_LAYERS:
        raise HTTPException(status_code=422, detail=f"Provide between 2 and {MAX_LAYERS} processed omics layers.")
    modalities = [str(layer.get("modality", "")) for layer in layers]
    if any(item not in ALLOWED_MODALITIES for item in modalities) or len(set(modalities)) != len(modalities):
        raise HTTPException(status_code=422, detail="Each layer must use a unique supported omics modality.")

    total_cells = 0
    for layer in layers:
        samples, features, values = layer.get("sample_ids"), layer.get("feature_ids"), layer.get("values")
        if not isinstance(samples, list) or not 3 <= len(samples) <= MAX_SAMPLES:
            raise HTTPException(status_code=422, detail=f"Each layer requires 3 to {MAX_SAMPLES} sample identifiers.")
        if not isinstance(features, list) or not 1 <= len(features) <= MAX_FEATURES:
            raise HTTPException(status_code=422, detail=f"Each layer requires 1 to {MAX_FEATURES} feature identifiers.")
        if len(set(samples)) != len(samples) or len(set(features)) != len(features):
            raise HTTPException(status_code=422, detail="Sample and feature identifiers must be unique within each layer.")
        if not isinstance(values, list) or len(values) != len(samples):
            raise HTTPException(status_code=422, detail="Each values matrix must have one row per sample.")
        total_cells += len(samples) * len(features)
    if total_cells > MAX_TOTAL_CELLS:
        raise HTTPException(status_code=413, detail=f"Integrated matrix exceeds the {MAX_TOTAL_CELLS:,}-cell limit.")

    shared_samples = [sample for sample in layers[0]["sample_ids"] if all(sample in layer["sample_ids"] for layer in layers[1:])]
    if len(shared_samples) < 3:
        raise HTTPException(status_code=422, detail="At least three matched sample identifiers are required across all layers.")

    # Validate bounded input values before resource admission so malformed user
    # data receives a deterministic 422 even when the host is under memory load.
    for layer in layers:
        expected_columns = len(layer["feature_ids"])
        for row in layer["values"]:
            if not isinstance(row, list) or len(row) != expected_columns:
                raise HTTPException(
                    status_code=422,
                    detail=f"{layer['modality']}: values must have one row per sample and one column per feature.",
                )
            try:
                finite = all(math.isfinite(float(value)) for value in row)
            except (TypeError, ValueError, OverflowError):
                finite = False
            if not finite:
                raise HTTPException(
                    status_code=422,
                    detail=f"{layer['modality']}: values must be finite numeric values; resolve missing values before integration.",
                )

    try:
        import numpy as np
    except ImportError:
        raise HTTPException(status_code=503, detail="NumPy is required for bounded processed-data PCA.") from None

    processed = []
    aggregate_scores = []
    estimated_bytes = total_cells * 8 * 5 + len(shared_samples) ** 2 * 8 * len(layers) * 3
    from app.config import get_settings
    from app.services.resource_manager import require_admission
    admission = require_admission(get_settings(), estimated_storage_bytes=0)
    if not admission.get("admitted") or admission.get("memory_limit_bytes", 0) < estimated_bytes:
        raise HTTPException(status_code=503, detail="Multi-omics analysis is waiting for sufficient RAM and resource admission.")

    for layer in layers:
        sample_positions = {sample: index for index, sample in enumerate(layer["sample_ids"])}
        selected_rows = [layer["values"][sample_positions[sample]] for sample in shared_samples]
        result, scores = _layer_result(layer["modality"], shared_samples, layer["feature_ids"], selected_rows, np)
        processed.append(result)
        aggregate_scores.append(scores)

    correlations = []
    for left_index in range(len(layers)):
        for right_index in range(left_index + 1, len(layers)):
            correlations.append({
                "modality_a": modalities[left_index], "modality_b": modalities[right_index],
                "matched_sample_count": len(shared_samples),
                "pearson_r_of_mean_feature_z_scores": round(_pearson(aggregate_scores[left_index], aggregate_scores[right_index]), 6)
                    if _pearson(aggregate_scores[left_index], aggregate_scores[right_index]) is not None else None,
            })
    return {
        "scope": "exploratory analysis of researcher-supplied processed matrices; no raw sequencing or mass-spectrometry processing",
        "matched_sample_ids": shared_samples,
        "layers": processed,
        "cross_layer_correlations": correlations,
        "resource_estimate_bytes": estimated_bytes,
        "limitations": "PCA and sample-level correlations are exploratory, do not establish causation, and do not correct batch effects or missing values. Correlations depend on normalization and matched sample design. Feature identifiers are retained without external pathway or gene annotation.",
    }
