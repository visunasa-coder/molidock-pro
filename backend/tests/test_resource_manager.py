from pathlib import Path
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from app.deps import get_current_user
from app.main import app
from app.services import resource_manager


@pytest.mark.parametrize("mode,threads,ram_cap,gpu_cap", [("balanced", 6, 6, 5), ("performance", 8, 8, 6)])
def test_resource_snapshot_reports_conservative_mode_budgets(
    tmp_path: Path, monkeypatch, mode: str, threads: int, ram_cap: int, gpu_cap: int
) -> None:
    monkeypatch.setattr(resource_manager.os, "cpu_count", lambda: 12)
    monkeypatch.setattr(resource_manager, "_available_memory_bytes", lambda: 12 * resource_manager.GIB)
    monkeypatch.setattr(resource_manager, "_gpu_snapshot", lambda: {"available": False, "devices": []})
    result = resource_manager.resource_snapshot(SimpleNamespace(storage_dir=tmp_path), mode)

    budget = result["advisory_budgets"]
    assert budget["cpu_threads"] == threads
    assert budget["job_ram_gib"] == ram_cap
    assert budget["gpu_memory_target_gib"] == gpu_cap
    assert budget["maximum_simultaneous_heavy_jobs"] == 1
    assert budget["hard_enforcement"] is False
    assert budget["additional_storage_headroom_bytes"] == min(
        resource_manager.AUTHORIZED_ADDITIONAL_BYTES,
        max(0, result["observed"]["storage_free_bytes"] - resource_manager.PROTECTED_FREE_BYTES),
    )


def test_resource_snapshot_reduces_ram_budget_and_rejects_unknown_mode(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(resource_manager, "_available_memory_bytes", lambda: 5 * resource_manager.GIB)
    monkeypatch.setattr(resource_manager, "_gpu_snapshot", lambda: {"available": False, "devices": []})
    result = resource_manager.resource_snapshot(SimpleNamespace(storage_dir=tmp_path))
    assert result["advisory_budgets"]["job_ram_gib"] == 3
    with pytest.raises(ValueError):
        resource_manager.resource_snapshot(SimpleNamespace(storage_dir=tmp_path), "turbo")


def test_resource_endpoint_requires_auth_and_reports_selected_mode(tmp_path: Path, monkeypatch) -> None:
    from test_api_security import ASGIClient
    from app.routers import health as health_router

    monkeypatch.setattr(health_router, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    monkeypatch.setattr(resource_manager, "_available_memory_bytes", lambda: 8 * resource_manager.GIB)
    monkeypatch.setattr(resource_manager, "_gpu_snapshot", lambda: {"available": False, "devices": []})
    client = ASGIClient()
    assert client.get("/health/resources").status_code == 401

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=123, is_active=True)
    try:
        response = client.get("/health/resources?mode=performance")
        assert response.status_code == 200
        assert response.json()["mode"] == "performance"
        assert client.get("/health/resources?mode=turbo").status_code == 422
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object enforcement is platform-specific")
def test_windows_job_object_contains_a_bounded_child_process() -> None:
    process = subprocess.Popen([sys.executable, "-c", "print('contained')"], stdout=subprocess.PIPE, text=True)
    handle = None
    try:
        handle = resource_manager.apply_process_limits(process, 512 * 1024**2)
        stdout, _ = process.communicate(timeout=10)
        assert process.returncode == 0
        assert stdout.strip() == "contained"
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
        resource_manager.close_process_limits(handle)
