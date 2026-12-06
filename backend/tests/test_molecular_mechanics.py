import math

import pytest
from fastapi import HTTPException

from app.services.molecular_design import minimize_molecule


@pytest.mark.parametrize("force_field", ["MMFF94", "MMFF94s", "UFF"])
def test_rdkit_geometry_optimization_returns_real_energies_and_coordinates(force_field: str, monkeypatch) -> None:
    monkeypatch.setattr("app.services.resource_manager.execution_budget", lambda *_args, **_kwargs: {
        "admitted": True, "available_ram_bytes": 4 * 1024**3, "memory_limit_bytes": 1024**3,
    })
    try:
        result = minimize_molecule("CCO", force_field_name=force_field, seed=17, max_iterations=200)
    except HTTPException as exc:
        if exc.status_code == 503:
            pytest.skip("RDKit core or force-field runtime is unavailable in this environment")
        raise

    assert result["force_field"] == force_field
    assert result["energy_units"] == "kcal/mol"
    assert result["converged"] is True
    assert math.isfinite(result["initial_potential_energy"])
    assert math.isfinite(result["final_potential_energy"])
    assert result["final_potential_energy"] <= result["initial_potential_energy"] + 1e-5
    assert result["atom_count_heavy"] == 3
    assert len(result["atoms"]) == 3
    assert all(len(atom["coordinates_angstrom"]) == 3 for atom in result["atoms"])
    assert "not binding free energy" in result["method"]["limitations"]


def test_mm_method_and_workload_limits_are_enforced(monkeypatch) -> None:
    monkeypatch.setattr("app.services.resource_manager.execution_budget", lambda *_args, **_kwargs: {
        "admitted": True, "available_ram_bytes": 4 * 1024**3, "memory_limit_bytes": 1024**3,
    })
    with pytest.raises(HTTPException) as method_error:
        minimize_molecule("CCO", force_field_name="semi-empirical")
    assert method_error.value.status_code == 422
    with pytest.raises(HTTPException) as size_error:
        minimize_molecule("C" * 81, force_field_name="UFF")
    assert size_error.value.status_code == 422


def test_live_resource_admission_prevents_mm_work_when_ram_is_low(monkeypatch) -> None:
    monkeypatch.setattr("app.services.resource_manager.execution_budget", lambda *_args, **_kwargs: {
        "admitted": False, "reason": "insufficient_available_ram",
    })
    with pytest.raises(HTTPException) as error:
        minimize_molecule("CCO")
    assert error.value.status_code == 503


def test_mm_admission_compares_estimated_memory_to_dynamic_budget(monkeypatch) -> None:
    monkeypatch.setattr("app.services.resource_manager.execution_budget", lambda *_args, **_kwargs: {
        "admitted": True, "available_ram_bytes": 4 * 1024**3, "memory_limit_bytes": 128 * 1024**2,
    })
    with pytest.raises(HTTPException) as error:
        minimize_molecule("CCO")
    assert error.value.status_code == 503
    assert "for this molecule" in error.value.detail
