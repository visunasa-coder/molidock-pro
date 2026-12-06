"""Local scientific-engine discovery with bounded, shell-free version probes."""

import hashlib
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
from typing import Any

from app.config import Settings

PROBE_TIMEOUT_SECONDS = 15
VINA_1_2_7_SHA256 = "F31F774F723BBA7BBE6E9D1C47577020EEA9A8DA16424284C043D22593570644"
VINA_1_2_7_FILENAME = "vina_1.2.7_linux_x86_64"
_LAST_VINA_EXECUTION: dict[str, str] = {}


def _security_policy_blocked(message: str) -> bool:
    text = message.casefold()
    return any(marker in text for marker in ("application control", "code integrity", "winerror 4551"))


def _probe(
    name: str,
    command: str | list[str],
    *,
    execution_supported: bool,
    expected_banner: str = "vina",
    probe_args: list[str] | None = None,
    configured: bool = True,
    adapter: str | None = None,
) -> dict[str, Any]:
    argv = shlex.split(command) if isinstance(command, str) and command else list(command) if command else []
    executable = argv[0] if argv else ""
    found = bool(executable and (shutil.which(executable) or Path(executable).is_file()))
    result = {
        "id": name,
        "available": False,
        "version": None,
        "executable_detected": found,
        "installed": found,
        "importable": None,
        "executable": False if not found else None,
        "security_blocked": False,
        "scientifically_verified": False,
        "scientific_validation": "not_assessed",
        "version_verified": False,
        "configured": configured,
        "execution_supported": execution_supported,
        "adapter": adapter if adapter is not None else "vina-compatible" if execution_supported else None,
        "resource_requirements": {"cpu": "configurable", "gpu": "not required"},
    }
    if not found:
        result["status"] = "unavailable"
        return result
    if not execution_supported:
        result["executable"] = None
        result["status"] = "detected_no_execution_adapter"
        return result
    try:
        completed = subprocess.run(
            [*argv, *(probe_args if probe_args is not None else ["--version"])],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_SECONDS,
            check=False,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        blocked = _security_policy_blocked(str(exc))
        result.update(
            status="blocked_by_security_policy" if blocked else "probe_failed",
            security_blocked=blocked,
            executable=False,
            diagnostic=(
                "Windows application-control or Code Integrity prevented this executable from starting. "
                "Keep protections enabled and consult the system security diagnostics for an approved binary."
                if blocked else "The bounded executable version probe failed or timed out."
            ),
        )
        return result
    output = (completed.stdout or "") + "\n" + (completed.stderr or "")
    blocked = _security_policy_blocked(output)
    if completed.returncode == 0 and expected_banner.casefold() in output.casefold():
        result.update(available=True, status="available", executable=True, version_verified=True)
        result["version"] = output.strip()[:160]
    else:
        result.update(
            status="blocked_by_security_policy" if blocked else "probe_failed",
            security_blocked=blocked,
            executable=False,
            diagnostic=(
                "Windows application-control or Code Integrity prevented this executable from starting. "
                "Keep protections enabled and consult the system security diagnostics for an approved binary."
                if blocked else "The bounded executable version probe did not return the expected engine banner."
            ),
        )
    return result


def _find_pinned_wsl_vina() -> dict[str, Any] | None:
    """Find the retained Vina binary only when its trusted digest matches exactly.

    Prefer the stable per-user engine directory. The temporary-directory scan is
    retained as a migration path for installations created by earlier releases.
    """
    wsl = shutil.which("wsl.exe") or shutil.which("wsl")
    if not wsl:
        return None

    candidates = [_managed_engine_dir() / VINA_1_2_7_FILENAME]
    candidates.extend(Path(tempfile.gettempdir()).glob("molidock-vina-integrity-*/" + VINA_1_2_7_FILENAME))
    for binary in candidates:
        if not binary.is_file():
            continue
        digest = hashlib.sha256()
        try:
            with binary.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
        except OSError:
            continue
        observed = digest.hexdigest().upper()
        if observed != VINA_1_2_7_SHA256:
            continue
        windows_path = str(binary.resolve())
        drive, remainder = os.path.splitdrive(windows_path)
        if len(drive) != 2 or not drive[0].isalpha():
            continue
        linux_path = "/mnt/" + drive[0].lower() + remainder.replace("\\", "/")
        return {
            "argv": [wsl, "-e", linux_path],
            "binary_path": windows_path,
            "recommended_command": f"wsl.exe -e {shlex.quote(linux_path)}",
            "sha256": observed,
            "managed": binary.parent.resolve() == _managed_engine_dir().resolve(),
        }
    return None


def _managed_engine_dir() -> Path:
    configured_engine_dir = os.environ.get("MOLIDOCK_ENGINE_DIR", "").strip()
    if configured_engine_dir:
        return Path(configured_engine_dir).expanduser()
    local_app_data = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return local_app_data / "MoliDockPro" / "engines"


def resolve_vina_command(settings: Settings) -> dict[str, Any] | None:
    """Return one version-verified Vina command and provenance for registry/jobs/health."""
    configured = _probe("autodock_vina", settings.vina_binary, execution_supported=True)
    if configured["available"]:
        argv = shlex.split(settings.vina_binary) if isinstance(settings.vina_binary, str) else list(settings.vina_binary)
        return {
            "argv": argv,
            "configured": True,
            "source": "configured",
            "status": "version_verified",
            "version": configured["version"],
            "probe": configured,
        }

    retained = _find_pinned_wsl_vina()
    if not retained:
        return None
    probe = _probe("autodock_vina", retained["argv"], execution_supported=True, configured=False)
    if not probe["available"]:
        return None
    managed = bool(retained.get("managed"))
    return {
        **retained,
        "configured": managed,
        "source": "application_managed" if managed else "legacy_temporary_fallback",
        "status": "version_verified" if managed else "available_not_configured",
        "version": probe["version"],
        "probe": probe,
    }


def record_vina_execution_success(*, version: str | None, sha256: str | None, job_id: str) -> None:
    """Record a successful worker docking execution for truthful process-local readiness."""
    _LAST_VINA_EXECUTION.clear()
    _LAST_VINA_EXECUTION.update({"version": version or "", "sha256": sha256 or "", "job_id": job_id})


def _execution_verified(runtime: dict[str, Any] | None) -> bool:
    if not runtime or not _LAST_VINA_EXECUTION:
        return False
    runtime_version = re.search(r"[0-9]+(?:\.[0-9]+){1,2}", str(runtime.get("version") or ""))
    execution_version = re.search(r"[0-9]+(?:\.[0-9]+){1,2}", _LAST_VINA_EXECUTION.get("version", ""))
    return (
        _LAST_VINA_EXECUTION.get("sha256", "") == (runtime.get("sha256") or "")
        and bool(runtime_version and execution_version and runtime_version.group(0) == execution_version.group(0))
    )


def _openbabel_diagnostics(command: str) -> dict[str, Any]:
    result = _probe(
        "openbabel",
        command,
        execution_supported=True,
        expected_banner="open babel",
        probe_args=["-V"],
        adapter="openbabel-converter",
    )
    executable = shlex.split(command)[0] if command else ""
    resolved = shutil.which(executable) or (str(Path(executable)) if Path(executable).is_file() else "")
    data_dirs: set[Path] = set()
    for variable in ("BABEL_DATADIR", "OBABEL_DATADIR", "OB_DATA_PATH"):
        value = os.environ.get(variable)
        if value:
            data_dirs.add(Path(value))
    if resolved:
        install = Path(resolved).resolve().parent
        data_dirs.update(
            {
                install / "data",
                install / "share" / "openbabel" / "3.1.1",
                install.parent / "share" / "openbabel" / "3.1.1",
            }
        )
    required_data = {"ring-fragments-index.txt", "UFF.prm"}
    located = {name: any((directory / name).is_file() for directory in data_dirs) for name in required_data}
    result.update(
        executable_path=resolved or None,
        conversion_execution_supported=result["available"],
        preparation_status=(
            "preparation_data_detected_unverified"
            if result["available"] and all(located.values())
            else "conversion_available_preparation_data_missing"
            if result["available"]
            else "unavailable"
        ),
        preparation_data_files=located,
        preparation_limitation=(
            "Executable/version probe does not validate scientific preparation output."
            if result["available"] and all(located.values())
            else "Required 3D preparation data files were not found in standard install/configured data locations; verify nonzero coordinates and charges before using generated PDBQT."
            if result["available"]
            else "Open Babel executable could not be verified."
        ),
    )
    return result


def get_engine_registry(settings: Settings) -> dict[str, Any]:
    """Describe supported and detected local engines without claiming adapters that do not exist."""
    runtime = resolve_vina_command(settings)
    if runtime:
        vina = dict(runtime["probe"])
        vina.update(
            status="execution_verified" if _execution_verified(runtime) else runtime["status"],
            source=runtime["source"],
            version_verified=bool(vina.get("available")),
            execution_verified=_execution_verified(runtime),
            configuration_required=not bool(runtime["configured"]),
            **({"binary_path": runtime["binary_path"]} if runtime.get("binary_path") else {}),
            **({"recommended_command": runtime["recommended_command"]} if runtime.get("recommended_command") else {}),
            **({"sha256": runtime["sha256"], "integrity_pin": VINA_1_2_7_SHA256} if runtime.get("sha256") else {}),
        )
    else:
        vina = _probe("autodock_vina", settings.vina_binary, execution_supported=True)
        vina.update(version_verified=False, execution_verified=False, source="unavailable")
    openbabel = _openbabel_diagnostics(settings.obabel_binary)
    smina_path = shutil.which("smina")
    gnina_path = shutil.which("gnina")
    engines = [vina]
    for engine_id, path in (("smina", smina_path), ("gnina", gnina_path)):
        engines.append({
            "id": engine_id,
            "available": False,
            "version": None,
            "executable_detected": bool(path),
            "installed": bool(path),
            "importable": None,
            "executable": None,
            "security_blocked": False,
            "scientifically_verified": False,
            "scientific_validation": "not_assessed",
            "execution_supported": False,
            "adapter": None,
            "status": "detected_no_execution_adapter" if path else "unavailable",
            "resource_requirements": {"cpu": "engine-dependent", "gpu": "optional/engine-dependent"},
        })
    return {
        "execution_mode": "single-process local worker",
        "engines": engines,
        "preparation_tools": [openbabel],
        "limitations": [
            "Only AutoDock Vina is wired into the docking execution pipeline.",
            "Smina and GNINA detection does not imply execution support.",
            "Open Babel version and format conversion do not prove complete ligand or receptor preparation; required data files and generated structures must be checked.",
            "Job workers and cancellation are process-local; this is not a distributed queue.",
        ],
    }
