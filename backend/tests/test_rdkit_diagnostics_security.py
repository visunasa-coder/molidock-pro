import pytest
from fastapi import HTTPException
from types import SimpleNamespace

from app.routers import scientific_jobs
from app.routers.scientific_jobs import MMJobIn, QSARJobIn, QSARJobRecordIn
from app.services import rdkit_diagnostics
from app.services.rdkit_diagnostics import _probe


def test_rdkit_native_application_control_failure_is_distinguished():
    def blocked_operation():
        raise ImportError("Windows Application Control policy blocked the native module")

    result = _probe("native_test", blocked_operation)
    assert result["installed"] is True
    assert result["importable"] is False
    assert result["executable"] is False
    assert result["security_blocked"] is True
    assert result["status"] == "blocked_by_application_control"
    assert result["scientifically_verified"] is False
    assert result["scientific_validation"] == "not_assessed"
    assert "Keep protections enabled" in result["detail"]


def test_rdkit_successful_smoke_probe_is_not_scientific_validation():
    result = _probe("native_test", lambda: "bounded fixture passed")
    assert result["installed"] is True
    assert result["importable"] is True
    assert result["executable"] is True
    assert result["security_blocked"] is False
    assert result["status"] == "runtime_smoke_passed"
    assert result["scientifically_verified"] is False
    assert result["scientific_validation"] == "not_assessed"


def test_dependent_job_guard_returns_actionable_503_before_queueing(monkeypatch):
    monkeypatch.setattr(rdkit_diagnostics, "probe_rdkit_capabilities", lambda: {
        "installed": True,
        "capabilities": [{"id": "conformer_generation_forcefield", "executable": False,
                          "security_blocked": True,
                          "detail": "Native RDKit module blocked by Application Control. Keep protections enabled."}],
    })
    with pytest.raises(HTTPException) as error:
        rdkit_diagnostics.require_rdkit_capabilities("conformer_generation_forcefield")
    assert error.value.status_code == 503
    assert error.value.detail["status"] == "security_blocked"
    assert "Keep protections enabled" in error.value.detail["message"]
    assert error.value.detail["scientifically_verified"] is False


def test_runtime_snapshot_is_returned_as_a_copy(monkeypatch):
    monkeypatch.setattr(rdkit_diagnostics, "_probe_rdkit_capabilities_cached", lambda: {"capabilities": [{"id": "probe"}]})
    first = rdkit_diagnostics.probe_rdkit_capabilities()
    first["capabilities"][0]["id"] = "mutated"
    second = rdkit_diagnostics.probe_rdkit_capabilities()
    assert second["capabilities"][0]["id"] == "probe"


@pytest.mark.parametrize(
    "submit,payload",
    [
        (scientific_jobs.submit_mm_job, MMJobIn(smiles="CCO")),
        (scientific_jobs.submit_qsar_job, QSARJobIn(endpoint="IC50", records=[
            QSARJobRecordIn(smiles=f"C{'C' * index}O", value=1, unit="nM") for index in range(12)
        ])),
    ],
)
def test_job_routes_reject_runtime_failure_before_queueing(monkeypatch, submit, payload):
    def reject(*_args, **_kwargs):
        raise HTTPException(status_code=503, detail={"status": "security_blocked"})

    monkeypatch.setattr(scientific_jobs, "require_rdkit_capabilities", reject)
    monkeypatch.setattr(scientific_jobs, "enqueue_scientific_job", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("blocked job must not be queued")))
    with pytest.raises(HTTPException) as error:
        submit(payload, db=object(), user=SimpleNamespace(id=7))
    assert error.value.status_code == 503
    assert error.value.detail["status"] == "security_blocked"
