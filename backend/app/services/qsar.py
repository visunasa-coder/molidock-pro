"""Bounded RDKit Morgan-fingerprint ridge QSAR with scaffold-separated evaluation."""

from __future__ import annotations

import hashlib
import json
import math
import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import QSARModel

MAX_DATASET_RECORDS = 1000
FINGERPRINT_BITS = 2048
MIN_SCAFFOLD_GROUPS = 5
RIDGE_ALPHAS = (0.01, 0.1, 1.0, 10.0)
UNIT_TO_MOLAR = {"M": 1.0, "mM": 1e-3, "uM": 1e-6, "nM": 1e-9, "pActivity": None}


def _rdkit_stack():
    try:
        import numpy as np
        from rdkit import Chem, DataStructs
        from rdkit.Chem import rdFingerprintGenerator
        from rdkit.Chem.Scaffolds import MurckoScaffold
    except ImportError as exc:
        raise HTTPException(status_code=503, detail="RDKit and NumPy are required for the bounded QSAR workflow.") from exc
    return np, Chem, DataStructs, rdFingerprintGenerator, MurckoScaffold


def _activity_to_p(endpoint: str, value: float, unit: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("Activity values must be finite numbers.")
    if unit not in UNIT_TO_MOLAR:
        raise ValueError("Activity units must be M, mM, uM, nM, or pActivity.")
    if unit == "pActivity":
        return float(value)
    if value <= 0:
        raise ValueError("Measured concentration activity values must be greater than zero.")
    molar = float(value) * UNIT_TO_MOLAR[unit]
    return -math.log10(molar)


def _fit_ridge(np, x, y, alpha: float):
    x_mean = x.mean(axis=0)
    y_mean = float(y.mean())
    centered_x = x - x_mean
    centered_y = y - y_mean
    matrix = centered_x @ centered_x.T
    matrix.flat[:: matrix.shape[0] + 1] += alpha
    weights = centered_x.T @ np.linalg.solve(matrix, centered_y)
    intercept = y_mean - float(x_mean @ weights)
    return weights, intercept


def _metrics(np, actual, predicted) -> dict:
    residual = actual - predicted
    rmse = float(np.sqrt(np.mean(residual**2)))
    mae = float(np.mean(np.abs(residual)))
    total = float(np.sum((actual - actual.mean()) ** 2))
    r2 = 1.0 - float(np.sum(residual**2)) / total if total > 1e-12 else None
    return {"count": int(actual.shape[0]), "rmse_p_activity": round(rmse, 6), "mae_p_activity": round(mae, 6), "r2": round(r2, 6) if r2 is not None else None}


def _fingerprints(np, Chem, DataStructs, generator, smiles: list[str]):
    matrix = np.zeros((len(smiles), FINGERPRINT_BITS), dtype=np.float64)
    molecules = []
    for row, text in enumerate(smiles):
        molecule = Chem.MolFromSmiles(text)
        if molecule is None:
            raise ValueError("An input SMILES could not be parsed after validation.")
        molecules.append(molecule)
        DataStructs.ConvertToNumpyArray(generator.GetFingerprint(molecule), matrix[row])
    return matrix, molecules


def _fit_qsar_payload(
    *,
    name: str,
    endpoint: str,
    records: list[dict],
    dataset_source: str = "user supplied",
    source_license: str = "not specified by researcher",
    budget: dict,
) -> dict:
    if endpoint not in {"IC50", "Ki", "Kd", "EC50"}:
        raise HTTPException(status_code=422, detail="Endpoint must be IC50, Ki, Kd, or EC50.")
    if not isinstance(records, list) or not 12 <= len(records) <= MAX_DATASET_RECORDS:
        raise HTTPException(status_code=422, detail=f"QSAR requires 12 to {MAX_DATASET_RECORDS} measured records.")
    if sum(len(str(row.get("smiles", ""))) for row in records if isinstance(row, dict)) > 250_000:
        raise HTTPException(status_code=413, detail="QSAR dataset structure text exceeds the bounded 250,000-character limit.")
    if len(name.strip()) > 160 or len(dataset_source) > 200 or len(source_license) > 120:
        raise HTTPException(status_code=422, detail="Model name or dataset provenance field is too long.")
    estimated_ram = 128 * 1024**2 + len(records) * (FINGERPRINT_BITS * 8 * 3 + len(records) * 8 * 2)
    if not budget.get("admitted") or budget.get("memory_limit_bytes", 0) < estimated_ram:
        raise HTTPException(status_code=503, detail="QSAR fitting is waiting for sufficient free RAM.")

    np, Chem, DataStructs, fingerprint_module, MurckoScaffold = _rdkit_stack()
    generator = fingerprint_module.GetMorganGenerator(radius=2, fpSize=FINGERPRINT_BITS)
    normalized = []
    structures_seen = set()
    try:
        for index, row in enumerate(records):
            if not isinstance(row, dict):
                raise ValueError("Each dataset item must be an object.")
            raw_smiles = row.get("smiles")
            if not isinstance(raw_smiles, str) or not raw_smiles.strip() or len(raw_smiles) > 4000:
                raise ValueError(f"Record {index + 1} has an invalid SMILES value.")
            molecule = Chem.MolFromSmiles(raw_smiles.strip())
            if molecule is None:
                raise ValueError(f"Record {index + 1} contains an invalid SMILES structure.")
            canonical = Chem.MolToSmiles(molecule, canonical=True, isomericSmiles=True)
            if canonical in structures_seen:
                raise ValueError("Duplicate canonical structures must be reviewed and reconciled before model fitting.")
            structures_seen.add(canonical)
            activity = _activity_to_p(endpoint, row.get("value"), row.get("unit"))
            scaffold_mol = MurckoScaffold.GetScaffoldForMol(molecule)
            scaffold = Chem.MolToSmiles(scaffold_mol, canonical=True, isomericSmiles=True) if scaffold_mol.GetNumAtoms() else canonical
            normalized.append({"smiles": canonical, "measured_value": float(row["value"]), "unit": row["unit"], "p_activity": activity, "scaffold": scaffold})
    except (KeyError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    unique_scaffolds = sorted({item["scaffold"] for item in normalized}, key=lambda value: hashlib.sha256(value.encode()).hexdigest())
    if len(unique_scaffolds) < MIN_SCAFFOLD_GROUPS:
        raise HTTPException(status_code=422, detail=f"At least {MIN_SCAFFOLD_GROUPS} distinct scaffold groups are required for an independent scaffold split.")
    scaffold_split = {scaffold: ("train", "train", "train", "validation", "test")[i % 5] for i, scaffold in enumerate(unique_scaffolds)}
    for row in normalized:
        row["split"] = scaffold_split[row["scaffold"]]
    split_indices = {split: [i for i, row in enumerate(normalized) if row["split"] == split] for split in ("train", "validation", "test")}
    if len(split_indices["train"]) < 6 or len(split_indices["validation"]) < 2 or len(split_indices["test"]) < 2:
        raise HTTPException(status_code=422, detail="Dataset scaffold grouping is too imbalanced for train, validation, and held-out test partitions.")

    smiles = [item["smiles"] for item in normalized]
    x, molecules = _fingerprints(np, Chem, DataStructs, generator, smiles)
    y = np.array([item["p_activity"] for item in normalized], dtype=np.float64)
    train_i, validation_i, test_i = (np.array(split_indices[key], dtype=int) for key in ("train", "validation", "test"))
    best = None
    for alpha in RIDGE_ALPHAS:
        try:
            weights, intercept = _fit_ridge(np, x[train_i], y[train_i], alpha)
        except np.linalg.LinAlgError:
            raise HTTPException(status_code=422, detail="Ridge regression could not solve this descriptor matrix.") from None
        validation_prediction = x[validation_i] @ weights + intercept
        validation_rmse = float(np.sqrt(np.mean((y[validation_i] - validation_prediction) ** 2)))
        if best is None or validation_rmse < best[0]:
            best = (validation_rmse, alpha)
    assert best is not None
    alpha = best[1]
    weights, intercept = _fit_ridge(np, x[train_i], y[train_i], alpha)
    test_metrics = _metrics(np, y[test_i], x[test_i] @ weights + intercept)
    validation_metrics = _metrics(np, y[validation_i], x[validation_i] @ weights + intercept)
    training_metrics = _metrics(np, y[train_i], x[train_i] @ weights + intercept)

    serialized = {
        "algorithm": "Ridge regression on RDKit Morgan radius-2 fingerprints",
        "rdkit_version": __import__("rdkit").rdBase.rdkitVersion,
        "numpy_version": np.__version__,
        "fingerprint_bits": FINGERPRINT_BITS,
        "ridge_alpha": alpha,
        "intercept": float(intercept),
        "weights": [float(value) for value in weights],
        "training_smiles": [smiles[i] for i in train_i],
        "training_p_activity": [float(y[i]) for i in train_i],
        "validation_rmse_p_activity": float(validation_metrics["rmse_p_activity"]),
        "applicability_domain": {"metric": "maximum Morgan fingerprint Tanimoto similarity to a training structure", "minimum_similarity": 0.3},
        "dataset_records": normalized,
        "split_method": "Deterministic scaffold-grouped 60/20/20 assignment; identical Murcko scaffold groups stay in one partition. Acyclic compounds use canonical structure as their group.",
        "random_seed": 0,
        "resource_estimate": {"cpu_threads_requested": 1, "estimated_ram_bytes": estimated_ram,
                              "available_ram_at_admission_bytes": budget["available_ram_bytes"],
                              "os_memory_limit_applied": False},
        "endpoint_transform": f"Measured {endpoint} concentration converted to p{endpoint} using molar units; pActivity inputs are accepted as already transformed.",
        "dataset_source": dataset_source.strip()[:200],
        "source_license": source_license.strip()[:120],
        "limitations": "This model is valid only for the supplied assay endpoint and dataset. Scaffold holdout metrics are not experimental validation. Do not extrapolate beyond its applicability domain; predicted values are not clinical or therapeutic claims.",
    }
    dataset_hash = hashlib.sha256(json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    metrics = {
        "endpoint": endpoint,
        "activity_units": "pActivity",
        "record_count": len(normalized),
        "scaffold_group_count": len(unique_scaffolds),
        "split_counts": {name: len(indices) for name, indices in split_indices.items()},
        "selected_alpha": alpha,
        "train": training_metrics,
        "validation": validation_metrics,
        "held_out_test": test_metrics,
        "dataset_sha256": dataset_hash,
        "method": serialized["algorithm"],
        "resource_estimate": serialized["resource_estimate"],
    }
    return {
        "name": name.strip()[:160] or f"{endpoint} QSAR",
        "endpoint": endpoint,
        "dataset_sha256": dataset_hash,
        "model_json": serialized,
        "metrics": metrics,
        "method": serialized["algorithm"],
        "limitations": serialized["limitations"],
    }


def fit_qsar_model(
    db: Session,
    user_id: int,
    *,
    name: str,
    endpoint: str,
    records: list[dict],
    dataset_source: str = "user supplied",
    source_license: str = "not specified by researcher",
    _lease_already_claimed: bool = False,
    _job_id: str | None = None,
) -> dict:
    if endpoint not in {"IC50", "Ki", "Kd", "EC50"}:
        raise HTTPException(status_code=422, detail="Endpoint must be IC50, Ki, Kd, or EC50.")
    if not isinstance(records, list) or not 12 <= len(records) <= MAX_DATASET_RECORDS:
        raise HTTPException(status_code=422, detail=f"QSAR requires 12 to {MAX_DATASET_RECORDS} measured records.")
    if sum(len(str(row.get("smiles", ""))) for row in records if isinstance(row, dict)) > 250_000:
        raise HTTPException(status_code=413, detail="QSAR dataset structure text exceeds the bounded 250,000-character limit.")
    if len(name.strip()) > 160 or len(dataset_source) > 200 or len(source_license) > 120:
        raise HTTPException(status_code=422, detail="Model name or dataset provenance field is too long.")
    from app.services.resource_manager import execution_budget
    from app.services.scientific_execution import run_isolated_scientific_task

    budget = execution_budget()
    estimated_ram = 128 * 1024**2 + len(records) * (FINGERPRINT_BITS * 8 * 3 + len(records) * 8 * 2)
    if not budget.get("admitted") or budget.get("memory_limit_bytes", 0) < estimated_ram:
        raise HTTPException(status_code=503, detail="QSAR fitting is waiting for sufficient free RAM.")
    computed = run_isolated_scientific_task(
        "qsar_fit",
        {"name": name, "endpoint": endpoint, "records": records, "dataset_source": dataset_source,
         "source_license": source_license, "budget": budget},
        budget,
        timeout_seconds=600,
        db=db,
        job_id=_job_id,
        lease_already_claimed=_lease_already_claimed,
    )
    computed["model_json"]["resource_estimate"]["os_memory_limit_applied"] = True
    computed["model_json"]["resource_estimate"]["memory_enforcement"] = computed["execution"]["memory_enforcement"]
    computed["metrics"]["resource_estimate"]["os_memory_limit_applied"] = True
    model = QSARModel(
        user_id=user_id,
        name=computed["name"],
        endpoint=computed["endpoint"],
        dataset_sha256=computed["dataset_sha256"],
        model_json=computed["model_json"],
        metrics_json=computed["metrics"],
    )
    db.add(model)
    db.commit()
    db.refresh(model)
    return {"id": model.id, "name": model.name, "created_at": model.created_at.isoformat(), "metrics": computed["metrics"], "method": computed["method"], "limitations": computed["limitations"], "execution": computed["execution"]}


def list_qsar_models(db: Session, user_id: int) -> list[dict]:
    rows = db.scalars(select(QSARModel).where(QSARModel.user_id == user_id).order_by(QSARModel.created_at.desc()).limit(100)).all()
    return [{"id": row.id, "name": row.name, "endpoint": row.endpoint, "created_at": row.created_at.isoformat(), "metrics": row.metrics_json} for row in rows]


def predict_qsar(db: Session, user_id: int, model_id: str, smiles_list: list[str]) -> dict:
    if not isinstance(smiles_list, list) or not 1 <= len(smiles_list) <= 100:
        raise HTTPException(status_code=422, detail="Prediction batches must contain 1 to 100 SMILES structures.")
    model = db.scalar(select(QSARModel).where(QSARModel.id == model_id, QSARModel.user_id == user_id))
    if model is None:
        raise HTTPException(status_code=404, detail="QSAR model not found.")
    np, Chem, DataStructs, fingerprint_module, _ = _rdkit_stack()
    generator = fingerprint_module.GetMorganGenerator(radius=2, fpSize=FINGERPRINT_BITS)
    metadata = model.model_json
    weights = np.array(metadata["weights"], dtype=np.float64)
    training_smiles = metadata["training_smiles"]
    training_molecules = [Chem.MolFromSmiles(value) for value in training_smiles]
    training_fps = [generator.GetFingerprint(molecule) for molecule in training_molecules]
    results = []
    for raw_smiles in smiles_list:
        if not isinstance(raw_smiles, str) or len(raw_smiles) > 4000:
            raise HTTPException(status_code=422, detail="Each prediction SMILES must be a string of at most 4,000 characters.")
        molecule = Chem.MolFromSmiles(raw_smiles)
        if molecule is None:
            raise HTTPException(status_code=422, detail="A prediction SMILES could not be parsed.")
        canonical = Chem.MolToSmiles(molecule, canonical=True, isomericSmiles=True)
        fp = generator.GetFingerprint(molecule)
        vector = np.zeros((FINGERPRINT_BITS,), dtype=np.float64)
        DataStructs.ConvertToNumpyArray(fp, vector)
        similarity = max((float(DataStructs.TanimotoSimilarity(fp, known)) for known in training_fps), default=0.0)
        prediction = float(vector @ weights + metadata["intercept"])
        results.append({
            "canonical_smiles": canonical,
            "predicted_p_activity": round(prediction, 6),
            "uncertainty_scale_p_activity": metadata["validation_rmse_p_activity"],
            "maximum_training_tanimoto": round(similarity, 6),
            "within_applicability_domain": similarity >= 0.3,
        })
    return {"model_id": model.id, "endpoint": model.endpoint, "predictions": results,
            "limitations": metadata["limitations"]}


def delete_qsar_model(db: Session, user_id: int, model_id: str) -> bool:
    row = db.scalar(select(QSARModel).where(QSARModel.id == model_id, QSARModel.user_id == user_id))
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True
