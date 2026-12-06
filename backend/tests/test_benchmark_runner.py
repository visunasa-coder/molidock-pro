from pathlib import Path

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import BenchmarkRun, BenchmarkTargetResult, User
from app.routers import benchmark_runner
from app.services import files as files_service


@pytest.fixture
def benchmark_context(tmp_path, monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = Session()
    owner = User(email="bench-owner@example.test", password_hash="x")
    other = User(email="bench-other@example.test", password_hash="x")
    db.add_all([owner, other])
    db.commit()
    storage = tmp_path / "storage"
    owned = storage / "users" / str(owner.id) / "case-1"
    owned.mkdir(parents=True)
    (owned / "receptor.pdbqt").write_text("REMARK receptor\n", encoding="utf-8")
    (owned / "ligand.pdbqt").write_text("REMARK ligand\n", encoding="utf-8")
    (owned / "native.sdf").write_text("valid reference container\n", encoding="utf-8")
    settings = type("SettingsStub", (), {"storage_dir": storage})()
    monkeypatch.setattr(benchmark_runner, "get_settings", lambda: settings)
    monkeypatch.setattr(files_service, "get_settings", lambda: settings)
    yield db, owner, other, storage, owned
    db.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def _payload(owned: Path) -> benchmark_runner.BenchmarkCreate:
    return benchmark_runner.BenchmarkCreate(
        title="Regression target",
        targets=[benchmark_runner.TargetManifest(
            target_id="pdb-TEST-lig-A", title="Curated structure",
            structure_source="User-provided experimental structure", structure_id="TEST",
            ligand_identifier="LIG:A", preparation_notes="Prepared PDBQT using user-verified protocol.",
            receptor_path=str(owned / "receptor.pdbqt"), ligand_path=str(owned / "ligand.pdbqt"),
            reference_path=str(owned / "native.sdf"), seeds=[17, 23],
        )],
        box={"center_x": 0, "center_y": 0, "center_z": 0, "size_x": 20, "size_y": 20, "size_z": 20, "exhaustiveness": 2, "num_modes": 2},
        assert_same_atom_order=True,
    )


def test_create_benchmark_snapshots_hashes_and_persists_per_seed_rows(benchmark_context):
    db, owner, _, _, owned = benchmark_context
    result = benchmark_runner.create_benchmark(_payload(owned), BackgroundTasks(), db, owner)
    assert result["status"] == "queued"
    assert result["aggregate"] == {}
    assert len(result["results"]) == 2
    assert {row["seed"] for row in result["results"]} == {17, 23}
    assert all(row["input_sha256"]["receptor_sha256"] for row in result["results"])
    assert len({row["target_id"] for row in result["results"]}) == 1
    run = db.get(BenchmarkRun, result["id"])
    assert run is not None and run.manifest_json[0]["assert_same_atom_order"] is True
    assert run.manifest_json[0]["structure_source"] == "User-provided experimental structure"
    assert run.manifest_json[0]["source_claim_verified"] is False
    assert len(db.scalars(select(BenchmarkTargetResult).where(BenchmarkTargetResult.run_id == result["id"])).all()) == 2


def test_benchmark_rejects_paths_owned_by_another_user(benchmark_context):
    db, owner, other, storage, owned = benchmark_context
    other_dir = storage / "users" / str(other.id)
    other_dir.mkdir(parents=True)
    other_receptor = other_dir / "receptor.pdbqt"
    other_receptor.write_text("REMARK private\n", encoding="utf-8")
    payload = _payload(owned).model_copy(deep=True)
    payload.targets[0].receptor_path = str(other_receptor)
    with pytest.raises(HTTPException) as exc:
        benchmark_runner.create_benchmark(payload, BackgroundTasks(), db, owner)
    assert exc.value.status_code == 403
    assert db.scalar(select(BenchmarkRun)) is None


def test_benchmark_rejects_duplicate_targets_and_unsupported_box(benchmark_context):
    db, owner, _, _, owned = benchmark_context
    payload = _payload(owned)
    second = payload.targets[0].model_copy(update={"seeds": [31]})
    payload.targets.append(second)
    with pytest.raises(HTTPException) as exc:
        benchmark_runner.create_benchmark(payload, BackgroundTasks(), db, owner)
    assert exc.value.status_code == 422
    assert db.scalar(select(BenchmarkRun)) is None


def test_benchmark_run_list_and_exports_are_owner_scoped(benchmark_context):
    db, owner, other, _, owned = benchmark_context
    result = benchmark_runner.create_benchmark(_payload(owned), BackgroundTasks(), db, owner)
    assert len(benchmark_runner.list_benchmarks(db, owner)["runs"]) == 1
    with pytest.raises(HTTPException) as exc:
        benchmark_runner.get_benchmark(result["id"], db, other)
    assert exc.value.status_code == 404
    exported = benchmark_runner.export_benchmark_csv(result["id"], db, owner)
    assert "target_id,seed,status" in exported.body.decode("utf-8")

