from app.config import Settings
from app.services.scientific_capability_registry import scientific_capability_registry


def _rdkit_probe(*, blocked=False):
    ids = ("smiles_parsing", "conformer_generation_forcefield", "fingerprints_similarity", "molecular_descriptors_lipinski")
    return {
        "installed": True, "importable": not blocked, "executable": not blocked,
        "security_blocked": blocked, "scientifically_verified": False,
        "scientific_validation": "not_assessed", "capabilities": [
            {"id": name, "executable": not blocked, "security_blocked": blocked}
            for name in ids
        ],
    }


def test_registry_reports_only_concrete_operations_with_limits(monkeypatch):
    monkeypatch.setattr("app.services.scientific_capability_registry.get_engine_registry", lambda _settings: {
        "engines": [{"id": "autodock_vina", "execution_verified": True}],
        "preparation_tools": [],
    })
    monkeypatch.setattr("app.services.scientific_capability_registry._module_available", lambda name: name in {"rdkit", "numpy"})
    monkeypatch.setattr("app.services.scientific_capability_registry.probe_rdkit_capabilities", _rdkit_probe)
    monkeypatch.setattr("app.services.scientific_capability_registry.shutil.which", lambda _name: None)

    registry = scientific_capability_registry(Settings(storage_dir="storage"))
    operations = {item["id"]: item for item in registry["operations"]}
    assert operations["molecular_docking"]["state"] == "ready"
    assert operations["molecular_mechanics_minimization"]["state"] == "ready"
    assert operations["fastq_quality"]["input_limit"].startswith("2 MiB")
    assert operations["uploaded_pdb_trajectory_analysis"]["scope"].endswith("does not execute molecular dynamics")
    assert operations["chembl_molecule_search"]["available"] is True
    assert "does not establish natural occurrence" in operations["chembl_molecule_search"]["scope"]
    assert operations["chembl_experimental_activities"]["available"] is True
    assert operations["lotus_natural_product_search"]["available"] is True
    assay = operations["independent_assay_multiobjective_analysis"]
    assert assay["available"] is True
    assert "no missing-value imputation" in assay["scope"]
    assert "O(M*N^2)" in assay["resource_control"]
    hit_selection = operations["independent_assay_hit_selection"]
    assert hit_selection["available"] is True
    assert "one endpoint/context/evidence/unit group" in hit_selection["resource_control"]
    assert "not proof of target engagement" in hit_selection["scope"]
    rdplmi_assay = operations["rdplmi_assay_analysis_reference"]
    assert rdplmi_assay["available"] is True
    assert "does not copy" in rdplmi_assay["scope"]
    optimization = operations["independent_parent_analog_assay_comparison"]
    assert optimization["available"] is True
    assert "no molecule generation" in optimization["scope"]
    lead_selection = operations["independent_assay_lead_selection"]
    assert lead_selection["available"] is True
    assert "complete candidate sets" in lead_selection["resource_control"]
    assert "does not infer missing values" in lead_selection["scope"]
    assert operations["coconut_read_only_catalog"]["state"] == "not_configured_or_schema_unavailable"
    assert operations["coconut_read_only_catalog"]["available"] is False
    assert operations["rdplmi_candidate_shortlist"]["state"] == "ready_with_provider_limits"
    assert operations["rdplmi_candidate_shortlist"]["available"] is True
    assert "not biological activity" in operations["rdplmi_candidate_shortlist"]["scope"]
    evidence_links = operations["rdplmi_candidate_evidence_links"]
    assert evidence_links["available"] is True
    assert "owner-scoped" in evidence_links["engine"]
    assert "do not validate" in evidence_links["scope"]
    assert operations["rdplmi_coconut_candidate_lookup"]["available"] is False
    target_structures = operations["rdplmi_target_structure_candidates"]
    assert target_structures["available"] is True
    assert "external-data consent" in target_structures["resource_control"]
    assert "does not establish exact gene-to-chain mapping" in target_structures["scope"]
    assert "molecular_dynamics" not in operations
    assert "quantum_chemistry" not in operations
    assert all(item["resource_control"] for item in registry["operations"])


def test_missing_optional_coconut_path_is_safe_and_does_not_cross_authorization_boundary(monkeypatch):
    monkeypatch.setattr("app.services.scientific_capability_registry._module_available", lambda _name: False)
    monkeypatch.setattr("app.services.scientific_capability_registry.probe_rdkit_capabilities", lambda: {"installed": False, "capabilities": []})
    monkeypatch.setattr("app.services.scientific_capability_registry.catalog_schema_available", lambda _path: (_ for _ in ()).throw(AssertionError("must not inspect an unconfigured catalog")))
    settings = type("SettingsWithoutOptionalCatalog", (), {})()
    registry = scientific_capability_registry(settings, engine_registry={"engines": [], "preparation_tools": []})
    operations = {item["id"]: item for item in registry["operations"]}
    coconut = operations["coconut_read_only_catalog"]
    assert coconut["state"] == "not_configured_or_schema_unavailable"
    assert coconut["available"] is False
    assert "path" not in str(coconut).casefold()
    assert operations["rdplmi_coconut_candidate_lookup"]["state"] == "not_configured_or_schema_unavailable"
    assert "path" not in str(operations["rdplmi_coconut_candidate_lookup"]).casefold()


def test_rdplmi_coconut_lookup_reports_read_only_catalog_only_when_schema_is_available(monkeypatch):
    monkeypatch.setattr("app.services.scientific_capability_registry._module_available", lambda _name: False)
    monkeypatch.setattr("app.services.scientific_capability_registry.probe_rdkit_capabilities", lambda: {"installed": False, "capabilities": []})
    monkeypatch.setattr("app.services.scientific_capability_registry.catalog_schema_available", lambda _path: True)
    settings = type("SettingsWithOptionalCatalog", (), {"scientific_data_mode": "SERVER_HOSTED", "server_coconut_catalog_path": "private-path-not-disclosed"})()

    registry = scientific_capability_registry(settings, engine_registry={"engines": [], "preparation_tools": []})
    operation = next(item for item in registry["operations"] if item["id"] == "rdplmi_coconut_candidate_lookup")

    assert operation["state"] == "ready_with_provider_limits"
    assert operation["available"] is True
    assert "read-only" in operation["engine"]
    assert "private-path-not-disclosed" not in str(operation)


def test_registry_reports_security_blocked_rdkit_without_claiming_scientific_validation(monkeypatch):
    monkeypatch.setattr("app.services.scientific_capability_registry._module_available", lambda _name: True)
    monkeypatch.setattr("app.services.scientific_capability_registry.probe_rdkit_capabilities", lambda: _rdkit_probe(blocked=True))
    registry = scientific_capability_registry(Settings(storage_dir="storage"), engine_registry={"engines": [], "preparation_tools": []})
    operations = {item["id"]: item for item in registry["operations"]}
    for name in ("molecular_mechanics_minimization", "qsar_ridge"):
        assert operations[name]["state"] == "security_blocked"
        assert operations[name]["available"] is False
        assert operations[name]["engine_readiness"]["installed"] is True
        assert operations[name]["engine_readiness"]["security_blocked"] is True
        assert operations[name]["engine_readiness"]["scientifically_verified"] is False
        assert operations[name]["engine_readiness"]["scientific_validation"] == "not_assessed"


def test_registry_discloses_missing_optional_scientific_engines(monkeypatch):
    monkeypatch.setattr("app.services.scientific_capability_registry.get_engine_registry", lambda _settings: {"engines": [], "preparation_tools": []})
    monkeypatch.setattr("app.services.scientific_capability_registry._module_available", lambda _name: False)
    monkeypatch.setattr("app.services.scientific_capability_registry.shutil.which", lambda _name: None)

    registry = scientific_capability_registry(Settings(storage_dir="storage"))
    operations = {item["id"]: item for item in registry["operations"]}
    assert operations["openbabel_structure_identity"]["state"] == "dependency_unavailable"
    assert operations["openbabel_structure_identity"]["available"] is False
    engine_states = {item["id"]: item["state"] for item in registry["detected_engines_without_enabled_adapters"]}
    assert engine_states["openmm"] == "not_detected"
    assert engine_states["xtb"] == "not_detected"
    assert any("No molecular dynamics" in item for item in registry["limitations"])
