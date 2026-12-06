from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException

from app.models import User
from app.routers import discovery_candidates, research
from app.main import include_release_rdplmi_routers
from app.routers.research import WorkspaceResultTransferIn, _transfer_snapshot


def test_disabled_release_does_not_mount_rdplmi_or_compatibility_routes():
    application = FastAPI()
    include_release_rdplmi_routers(application, enabled=False)
    paths = set(application.openapi()["paths"])
    assert not any(path.startswith("/rdplmi") for path in paths)
    assert not any("attach-rdplmi" in path for path in paths)


def test_enabled_release_keeps_rdplmi_routes_available():
    application = FastAPI()
    include_release_rdplmi_routers(application, enabled=True)
    paths = set(application.openapi()["paths"])
    assert "/rdplmi/overview" in paths
    assert "/research/sessions/{session_id}/attach-rdplmi/{record_id}" in paths


def test_disabled_release_rejects_rdplmi_transfer_at_backend(monkeypatch):
    monkeypatch.setattr(research, "get_settings", lambda: SimpleNamespace(release_rdplmi_enabled=False))
    payload = WorkspaceResultTransferIn(
        source_workspace="docking", source_module="docking", result_type="docking_job",
        result_id="owned-result", target_workspace="rdplmi", target_module="rdplmi",
    )
    with pytest.raises(HTTPException) as exc:
        _transfer_snapshot(None, User(id=1), payload)
    assert exc.value.status_code == 404


def test_disabled_release_rejects_rdplmi_candidate_lineage_at_backend(monkeypatch):
    monkeypatch.setattr(discovery_candidates, "get_settings", lambda: SimpleNamespace(release_rdplmi_enabled=False))
    with pytest.raises(HTTPException) as exc:
        discovery_candidates.create_candidate_review(
            SimpleNamespace(rdplmi_project_id="project", rdplmi_candidate_id="candidate"),
            db=None, user=None,
        )
    assert exc.value.status_code == 404
