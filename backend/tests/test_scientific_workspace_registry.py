from app.services.scientific_workspace_registry import scientific_workspace_registry
from app.routers import health


def test_registry_exposes_six_workspaces_and_existing_module_keys():
    registry = scientific_workspace_registry({"operations": []})
    assert [workspace["id"] for workspace in registry["workspaces"]] == [
        "docking", "bioinformatics", "discovery", "modelling", "vaccine", "rdplmi"
    ]
    modules = {module["id"]: module for module in registry["modules"]}
    for workspace in registry["workspaces"]:
        assert workspace["default_module"] in workspace["modules"]
        assert workspace["module_count"] == len(workspace["modules"])
    assert {"docking", "viewer", "pockets", "screening"}.issubset(modules)
    assert {"chemistry", "hits", "leads", "optimization", "admet", "qsar"}.issubset(modules)


def test_registry_joins_live_operation_evidence_without_promoting_unverified_modules():
    registry = scientific_workspace_registry({"operations": [
        {"id": "lotus_natural_product_search", "state": "ready_with_provider_limits", "available": True},
        {"id": "molecular_docking", "state": "engine_unavailable_or_unverified", "available": False},
    ]})
    modules = {module["id"]: module for module in registry["modules"]}
    assert modules["data"]["status"] == "VERIFIED LIVE"
    assert modules["chemistry"]["capabilities"][0]["available"] is True
    assert modules["docking"]["capabilities"][0]["available"] is False
    assert modules["docking"]["status"] == "PARTIALLY IMPLEMENTED"
    discovery = next(item for item in registry["workspaces"] if item["id"] == "discovery")
    assert discovery["available_module_count"] >= 1


def test_release_workspace_catalog_excludes_rdplmi_without_damaging_other_workspaces():
    registry = scientific_workspace_registry({"operations": []}, include_rdplmi=False)
    workspace_ids = {workspace["id"] for workspace in registry["workspaces"]}
    module_ids = {module["id"] for module in registry["modules"]}
    assert workspace_ids == {"docking", "bioinformatics", "discovery", "modelling", "vaccine"}
    assert "rdplmi" not in module_ids
    assert all("rdplmi" not in module["workspace_ids"] for module in registry["modules"])
    for workspace in registry["workspaces"]:
        assert workspace["default_module"] in workspace["modules"]


def test_authenticated_capability_handler_includes_workspace_catalog(monkeypatch):
    class Settings:
        prepare_receptor_binary = None
        release_rdplmi_enabled = True

    engine_registry = {"engines": [{"id": "autodock_vina", "available": False}], "preparation_tools": []}
    monkeypatch.setattr(health, "get_settings", lambda: Settings())
    monkeypatch.setattr(health, "get_engine_registry", lambda _settings: engine_registry)
    monkeypatch.setattr(health, "scientific_capability_registry", lambda *_args: {"operations": []})
    result = health.scientific_capabilities(_user=object())
    assert len(result["scientific_registry"]["workspaces"]) == 6
    assert {workspace["id"] for workspace in result["scientific_registry"]["workspaces"]} == {
        "docking", "bioinformatics", "discovery", "modelling", "vaccine", "rdplmi"
    }


def test_production_capability_handler_hides_rdplmi_operations_and_workspace(monkeypatch):
    class Settings:
        prepare_receptor_binary = None
        release_rdplmi_enabled = False

    engine_registry = {"engines": [{"id": "autodock_vina", "available": False}], "preparation_tools": []}
    monkeypatch.setattr(health, "get_settings", lambda: Settings())
    monkeypatch.setattr(health, "get_engine_registry", lambda _settings: engine_registry)
    monkeypatch.setattr(health, "scientific_capability_registry", lambda *_args: {"operations": [
        {"id": "rdplmi_private_operation", "available": True},
        {"id": "sequence_analysis", "available": True},
    ]})
    result = health.scientific_capabilities(_user=object())["scientific_registry"]
    assert "rdplmi_private_operation" not in {operation["id"] for operation in result["operations"]}
    assert {workspace["id"] for workspace in result["workspaces"]} == {
        "docking", "bioinformatics", "discovery", "modelling", "vaccine"
    }

