import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import QSARModel, User
from app.services.qsar import delete_qsar_model, fit_qsar_model, list_qsar_models, predict_qsar


SYNTHETIC_SOFTWARE_FIXTURE = [
    "CCO", "CCC", "CCCC", "CCN", "CCCl", "CCBr", "CCS", "CCF",
    "c1ccccc1", "Cc1ccccc1", "Oc1ccccc1", "Nc1ccccc1",
    "C1CCCCC1", "C1CCNCC1", "C1CCCCO1", "C1CCOC1",
    "C1CC1", "C1CCC1", "C1CCCC1", "C1CCCCCC1",
]


def _setup_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return engine


def test_qsar_scaffold_split_fit_prediction_persistence_and_ownership(monkeypatch) -> None:
    monkeypatch.setattr("app.services.resource_manager.execution_budget", lambda *_args, **_kwargs: {
        "admitted": True, "available_ram_bytes": 8 * 1024**3, "memory_limit_bytes": 6 * 1024**3,
    })
    engine = _setup_db()
    with Session(engine) as db:
        owner = User(email="qsar-owner@example.test", password_hash="x")
        other = User(email="qsar-other@example.test", password_hash="x")
        db.add_all([owner, other])
        db.commit()
        records = [{"smiles": smiles, "value": 10 ** (index % 4), "unit": "nM"} for index, smiles in enumerate(SYNTHETIC_SOFTWARE_FIXTURE)]
        result = fit_qsar_model(db, owner.id, name="Fixture model", endpoint="IC50", records=records,
                                dataset_source="synthetic software fixture", source_license="test-only")
        model = db.get(QSARModel, result["id"])
        groups = {}
        for row in model.model_json["dataset_records"]:
            groups.setdefault(row["scaffold"], set()).add(row["split"])
        assert all(len(splits) == 1 for splits in groups.values())
        assert set(result["metrics"]["split_counts"]) == {"train", "validation", "test"}
        assert result["metrics"]["held_out_test"]["count"] >= 2
        assert result["metrics"]["dataset_sha256"] == model.dataset_sha256
        prediction = predict_qsar(db, owner.id, model.id, [SYNTHETIC_SOFTWARE_FIXTURE[0]])
        assert prediction["predictions"][0]["within_applicability_domain"] is True
        assert prediction["predictions"][0]["maximum_training_tanimoto"] == 1.0
        assert list_qsar_models(db, owner.id)[0]["id"] == model.id
        with pytest.raises(HTTPException) as denied:
            predict_qsar(db, other.id, model.id, ["CCO"])
        assert denied.value.status_code == 404
        assert delete_qsar_model(db, owner.id, model.id) is True
        assert list_qsar_models(db, owner.id) == []
    engine.dispose()


def test_qsar_refuses_duplicate_structures_and_bad_activity_units(monkeypatch) -> None:
    monkeypatch.setattr("app.services.resource_manager.execution_budget", lambda *_args, **_kwargs: {
        "admitted": True, "available_ram_bytes": 8 * 1024**3, "memory_limit_bytes": 6 * 1024**3,
    })
    engine = _setup_db()
    with Session(engine) as db:
        owner = User(email="qsar-validation@example.test", password_hash="x")
        db.add(owner)
        db.commit()
        rows = [{"smiles": smiles, "value": 1.0, "unit": "nM"} for smiles in SYNTHETIC_SOFTWARE_FIXTURE]
        rows[1]["smiles"] = "OCC"
        with pytest.raises(HTTPException) as duplicate:
            fit_qsar_model(db, owner.id, name="x", endpoint="IC50", records=rows)
        assert duplicate.value.status_code == 422
        rows[1]["smiles"] = SYNTHETIC_SOFTWARE_FIXTURE[1]
        rows[1]["unit"] = "ug/mL"
        with pytest.raises(HTTPException) as unit:
            fit_qsar_model(db, owner.id, name="x", endpoint="IC50", records=rows)
        assert unit.value.status_code == 422
    engine.dispose()


def test_qsar_resource_admission_rejects_insufficient_ram(monkeypatch) -> None:
    monkeypatch.setattr("app.services.resource_manager.execution_budget", lambda *_args, **_kwargs: {
        "admitted": False, "reason": "insufficient_available_ram",
    })
    engine = _setup_db()
    with Session(engine) as db:
        owner = User(email="qsar-memory@example.test", password_hash="x")
        db.add(owner)
        db.commit()
        rows = [{"smiles": smiles, "value": 1.0, "unit": "nM"} for smiles in SYNTHETIC_SOFTWARE_FIXTURE]
        with pytest.raises(HTTPException) as error:
            fit_qsar_model(db, owner.id, name="x", endpoint="IC50", records=rows)
        assert error.value.status_code == 503
    engine.dispose()
