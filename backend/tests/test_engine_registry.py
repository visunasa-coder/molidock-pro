import subprocess
import hashlib
from types import SimpleNamespace

from app.services import engine_registry


def test_vina_registry_verifies_version_using_shell_free_command(monkeypatch):
    monkeypatch.setattr(engine_registry.shutil, "which", lambda name: "C:/tools/vina.exe" if name == "vina.exe" else None)
    calls = []
    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout="AutoDock Vina v1.2.7\n", stderr="")
    monkeypatch.setattr(engine_registry.subprocess, "run", run)
    result = engine_registry._probe("autodock_vina", "vina.exe", execution_supported=True)
    assert result["available"] is True
    assert result["version"] == "AutoDock Vina v1.2.7"
    assert calls[0][0] == ["vina.exe", "--version"]
    assert calls[0][1]["shell"] is False
    assert calls[0][1]["timeout"] <= 15
    assert result["installed"] is True
    assert result["executable"] is True
    assert result["scientifically_verified"] is False
    assert result["scientific_validation"] == "not_assessed"


def test_vina_application_control_failure_is_reported_without_bypass(monkeypatch):
    monkeypatch.setattr(engine_registry.shutil, "which", lambda _name: "C:/tools/vina.exe")
    monkeypatch.setattr(engine_registry.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("Windows Application Control policy prevented execution")))
    result = engine_registry._probe("autodock_vina", "vina.exe", execution_supported=True)
    assert result["status"] == "blocked_by_security_policy"
    assert result["security_blocked"] is True
    assert result["executable"] is False
    assert result["scientifically_verified"] is False
    assert "Keep protections enabled" in result["diagnostic"]


def test_non_vina_banner_is_not_reported_as_available(monkeypatch):
    monkeypatch.setattr(engine_registry.shutil, "which", lambda name: "C:/tools/not-vina.exe")
    monkeypatch.setattr(engine_registry.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout="unknown tool", stderr=""))
    result = engine_registry._probe("autodock_vina", "not-vina.exe", execution_supported=True)
    assert result["available"] is False
    assert result["status"] == "probe_failed"


def test_undetected_vina_is_unavailable_without_subprocess(monkeypatch):
    monkeypatch.setattr(engine_registry.shutil, "which", lambda _name: None)
    monkeypatch.setattr(engine_registry.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not run")))
    result = engine_registry._probe("autodock_vina", "missing-vina", execution_supported=True)
    assert result["status"] == "unavailable"


def test_registry_recovers_only_digest_pinned_wsl_vina_when_not_configured(tmp_path, monkeypatch):
    integrity_dir = tmp_path / "molidock-vina-integrity-test"
    integrity_dir.mkdir()
    binary = integrity_dir / engine_registry.VINA_1_2_7_FILENAME
    binary.write_bytes(b"verified binary fixture")
    digest = hashlib.sha256(binary.read_bytes()).hexdigest().upper()
    monkeypatch.setattr(engine_registry.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(engine_registry, "_managed_engine_dir", lambda: tmp_path / "managed-empty")
    monkeypatch.setattr(engine_registry, "VINA_1_2_7_SHA256", digest)

    def which(name):
        if name in {"wsl.exe", "wsl"} or name.endswith("wsl.exe"):
            return "C:/Windows/wsl.exe"
        if name == "obabel":
            return "C:/tools/obabel.exe"
        return None

    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        if argv[0].endswith("wsl.exe"):
            return SimpleNamespace(returncode=0, stdout="AutoDock Vina v1.2.7\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="Open Babel 3.1.1\n", stderr="")

    monkeypatch.setattr(engine_registry.shutil, "which", which)
    monkeypatch.setattr(engine_registry.subprocess, "run", run)
    result = engine_registry.get_engine_registry(SimpleNamespace(vina_binary="vina", obabel_binary="obabel"))

    vina = result["engines"][0]
    assert vina["available"] is True
    assert vina["configured"] is False
    assert vina["status"] == "available_not_configured"
    assert vina["version"] == "AutoDock Vina v1.2.7"
    assert vina["sha256"] == digest
    assert vina["recommended_command"].startswith("wsl.exe -e '")
    assert calls[0][0][:2] == ["C:/Windows/wsl.exe", "-e"]
    assert calls[0][1]["shell"] is False
    assert calls[0][1]["timeout"] <= 15


def test_registry_prefers_digest_pinned_managed_wsl_vina(tmp_path, monkeypatch):
    managed = tmp_path / "managed-engines"
    managed.mkdir()
    binary = managed / engine_registry.VINA_1_2_7_FILENAME
    binary.write_bytes(b"managed verified binary fixture")
    digest = hashlib.sha256(binary.read_bytes()).hexdigest().upper()
    monkeypatch.setattr(engine_registry, "_managed_engine_dir", lambda: managed)
    monkeypatch.setattr(engine_registry, "_LAST_VINA_EXECUTION", {})
    monkeypatch.setattr(engine_registry.tempfile, "gettempdir", lambda: str(tmp_path / "empty-temp"))
    monkeypatch.setattr(engine_registry, "VINA_1_2_7_SHA256", digest)
    monkeypatch.setattr(
        engine_registry.shutil,
        "which",
        lambda name: "C:/Windows/wsl.exe" if name in {"wsl.exe", "wsl"} or name.endswith("wsl.exe") else None,
    )
    monkeypatch.setattr(
        engine_registry.subprocess,
        "run",
        lambda argv, **kwargs: SimpleNamespace(returncode=0, stdout="AutoDock Vina v1.2.7", stderr=""),
    )

    runtime = engine_registry.resolve_vina_command(SimpleNamespace(vina_binary="vina"))

    assert runtime["configured"] is True
    assert runtime["source"] == "application_managed"
    assert runtime["status"] == "version_verified"
    assert runtime["binary_path"] == str(binary.resolve())
    assert runtime["sha256"] == digest
    assert engine_registry._execution_verified(runtime) is False
    engine_registry.record_vina_execution_success(version="1.2.7", sha256=digest, job_id="fixture-job")
    assert engine_registry._execution_verified(runtime) is True


def test_pinned_wsl_vina_discovery_rejects_wrong_digest(tmp_path, monkeypatch):
    integrity_dir = tmp_path / "molidock-vina-integrity-test"
    integrity_dir.mkdir()
    (integrity_dir / engine_registry.VINA_1_2_7_FILENAME).write_bytes(b"not trusted")
    monkeypatch.setattr(engine_registry.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(engine_registry, "_managed_engine_dir", lambda: tmp_path / "managed-empty")
    monkeypatch.setattr(engine_registry.shutil, "which", lambda name: "C:/Windows/wsl.exe" if name == "wsl.exe" else None)
    assert engine_registry._find_pinned_wsl_vina() is None


def test_openbabel_registry_reports_conversion_and_preparation_separately(monkeypatch):
    monkeypatch.setattr(engine_registry.shutil, "which", lambda name: "C:/tools/obabel.exe" if name == "obabel" else None)
    monkeypatch.setattr(
        engine_registry.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=0, stdout="Open Babel 3.1.1", stderr=""),
    )
    result = engine_registry._openbabel_diagnostics("obabel")
    assert result["available"] is True
    assert result["version"] == "Open Babel 3.1.1"
    assert result["adapter"] == "openbabel-converter"
    assert result["conversion_execution_supported"] is True
    assert result["preparation_status"] == "conversion_available_preparation_data_missing"
    assert "generated PDBQT" in result["preparation_limitation"]
