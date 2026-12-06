"""Conservative resource snapshots and workload admission estimates.

These limits are advisory: this module does not impose OS-level CPU, memory,
or GPU quotas on scientific child processes.
"""

from __future__ import annotations

import os
import ctypes
import signal
import shutil
import subprocess
from pathlib import Path

from app.config import Settings
from app.services.storage_accounting import require_storage_capacity, storage_snapshot

GIB = 1024**3
PROTECTED_FREE_BYTES = 50 * GIB
AUTHORIZED_ADDITIONAL_BYTES = 60 * GIB
TEMPORARY_WORKSPACE_BYTES = 10 * GIB
DISPOSABLE_CACHE_BYTES = 5 * GIB
MINIMUM_ADMISSION_RAM_BYTES = 512 * 1024**2


def _available_memory_bytes() -> int | None:
    if os.name == "nt":
        try:
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullAvailPhys)
        except (AttributeError, OSError):
            pass
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def _gpu_snapshot() -> dict:
    """Return an NVIDIA telemetry snapshot when nvidia-smi is available."""
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"],
            check=True, capture_output=True, text=True, timeout=2, shell=False,
        )
        rows = []
        for line in result.stdout.splitlines():
            fields = [part.strip() for part in line.split(",")]
            if len(fields) == 3:
                rows.append({"utilization_percent": int(fields[0]), "memory_used_mib": int(fields[1]), "memory_total_mib": int(fields[2])})
        return {"available": bool(rows), "devices": rows}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {"available": False, "devices": [], "reason": "nvidia_smi_unavailable"}


def resource_snapshot(settings: Settings, mode: str = "balanced") -> dict:
    """Describe observed resources and conservative budgets without allocating them."""
    if mode not in {"balanced", "performance"}:
        raise ValueError("mode must be balanced or performance")
    logical_cpus = max(1, os.cpu_count() or 1)
    available_ram = _available_memory_bytes()
    ram_gib = available_ram / GIB if available_ram is not None else None
    cpu_cap = 6 if mode == "balanced" else 8
    ram_cap_gib = 6 if mode == "balanced" else 8
    gpu_cap_gib = 5 if mode == "balanced" else 6
    effective_ram_gib = min(ram_cap_gib, max(0, int(ram_gib - 2))) if ram_gib is not None else None

    storage_path = settings.storage_dir.resolve()
    storage = storage_snapshot(storage_path, database_url=getattr(settings, "database_url", None))
    return {
        "mode": mode,
        "observed": {
            "logical_cpus": logical_cpus,
            "available_ram_bytes": available_ram,
            "storage_volume": str(storage_path.anchor or storage_path),
            "storage_free_bytes": storage["volume_free_bytes"],
            "storage_total_bytes": storage["volume_total_bytes"],
            "managed_storage_bytes": storage["managed_bytes"],
            "accounted_storage_bytes": storage["accounted_bytes"],
            "sqlite_database_bytes": storage["sqlite_database_bytes"],
            "managed_storage_by_category_bytes": storage["by_category_bytes"],
            "gpu": _gpu_snapshot(),
        },
        "advisory_budgets": {
            "cpu_threads": min(cpu_cap, logical_cpus),
            "job_ram_gib": effective_ram_gib,
            "job_ram_cap_gib": ram_cap_gib,
            "gpu_memory_target_gib": gpu_cap_gib,
            "maximum_simultaneous_heavy_jobs": 1,
            "protected_free_disk_bytes": PROTECTED_FREE_BYTES,
            "additional_storage_headroom_bytes": storage["effective_admission_headroom_bytes"],
            "temporary_workspace_cap_bytes": TEMPORARY_WORKSPACE_BYTES,
            "disposable_cache_cap_bytes": DISPOSABLE_CACHE_BYTES,
            "hard_enforcement": False,
        },
        "limitations": [
            "Docking and converter subprocesses receive OS-enforced memory limits (Windows Job Objects or POSIX RLIMIT_AS) and POSIX CPU-time limits; other scientific modules are not yet connected to this manager.",
            "CPU-thread counts are passed to Vina as a request; Windows does not enforce a CPU scheduling quota. GPU budgets remain admission guidance only.",
            "Managed streamed uploads, selected-record retrieval, and MM/QSAR queue reservations use a persistent database storage-admission mutex. This is application admission, not an OS filesystem quota; outputs from other writers are accounted after they appear.",
            "Storage accounting scans regular files under the configured application storage root and includes active reservations; external PostgreSQL storage and files outside this root cannot be locally measured.",
            "GPU telemetry requires nvidia-smi and reports NVIDIA devices only.",
        ],
    }


def execution_budget(settings: Settings | None = None, mode: str = "balanced") -> dict:
    """Compute conservative per-process limits from current free system resources."""
    if mode not in {"balanced", "performance"}:
        raise ValueError("mode must be balanced or performance")
    logical_cpus = max(1, os.cpu_count() or 1)
    available_ram = _available_memory_bytes()
    if available_ram is None:
        return {"admitted": False, "reason": "available_memory_unavailable"}
    cap_gib = 6 if mode == "balanced" else 8
    memory_limit = min(cap_gib * GIB, available_ram - 2 * GIB)
    if memory_limit < MINIMUM_ADMISSION_RAM_BYTES:
        return {"admitted": False, "reason": "insufficient_available_ram", "available_ram_bytes": available_ram}
    return {
        "admitted": True,
        "cpu_threads": min(6 if mode == "balanced" else 8, logical_cpus),
        "memory_limit_bytes": memory_limit,
        "available_ram_bytes": available_ram,
        "storage_headroom_bytes": max(0, shutil.disk_usage(getattr(settings, "storage_dir", Path.cwd()) if settings else Path.cwd()).free - PROTECTED_FREE_BYTES),
    }


def apply_process_limits(process: subprocess.Popen, memory_limit_bytes: int):
    """Apply an enforceable process/child-tree memory and lifetime limit.

    Windows uses a Job Object. POSIX uses preexec_fn resource limits and must
    therefore be configured before spawning; use ``process_limit_kwargs`` there.
    """
    if os.name != "nt":
        return None
    if not hasattr(process, "_handle"):
        # Test doubles and nonstandard wrappers cannot be attached to a Job Object.
        return None

    class BasicLimitInformation(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", ctypes.c_ulong), ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_ulong),
            ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_ulong), ("SchedulingClass", ctypes.c_ulong),
        ]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]

    class ExtendedLimitInformation(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimitInformation), ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    kernel.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
    kernel.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.CreateJobObjectW(None, None)
    if not handle:
        raise OSError(ctypes.get_last_error(), "Could not create Windows Job Object")
    limits = ExtendedLimitInformation()
    limits.BasicLimitInformation.LimitFlags = 0x200 | 0x2000  # JOB_MEMORY | KILL_ON_JOB_CLOSE
    limits.JobMemoryLimit = memory_limit_bytes
    if not kernel.SetInformationJobObject(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        error = ctypes.get_last_error()
        kernel.CloseHandle(handle)
        raise OSError(error, "Could not configure Windows Job Object memory limit")
    if not kernel.AssignProcessToJobObject(handle, ctypes.c_void_p(process._handle)):
        error = ctypes.get_last_error()
        kernel.CloseHandle(handle)
        raise OSError(error, "Could not contain process in Windows Job Object")
    return handle


def close_process_limits(handle) -> None:
    if handle and os.name == "nt":
        ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(handle)


def process_limit_kwargs(memory_limit_bytes: int, cpu_seconds: int = 10_800) -> dict:
    """Return POSIX pre-exec limits; Windows limits are attached after Popen."""
    if os.name == "nt":
        return {}
    parent_pid = os.getpid()

    def apply_posix_limits() -> None:
        import resource
        import sys

        if sys.platform.startswith("linux"):
            # WSL/Linux: ensure an orphaned scientific worker cannot outlive the API parent.
            libc = ctypes.CDLL(None, use_errno=True)
            prctl = libc.prctl
            prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
            prctl.restype = ctypes.c_int
            if prctl(1, signal.SIGKILL, 0, 0, 0) != 0:  # PR_SET_PDEATHSIG
                raise OSError(ctypes.get_errno(), "Could not set scientific worker parent-death signal")
            if os.getppid() != parent_pid:
                os.kill(os.getpid(), signal.SIGKILL)

        resource.setrlimit(resource.RLIMIT_AS, (memory_limit_bytes, memory_limit_bytes))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 60))

    return {"preexec_fn": apply_posix_limits}


def require_admission(settings: Settings, estimated_storage_bytes: int = 0) -> dict:
    """Reject work that violates live RAM or protected-storage budgets."""
    budget = execution_budget(settings)
    if not budget.get("admitted"):
        return budget
    storage = require_storage_capacity(getattr(settings, "storage_dir", Path.cwd()), estimated_storage_bytes,
                                       database_url=getattr(settings, "database_url", None))
    if not storage.get("admitted"):
        return storage
    budget.update(storage)
    return budget
