from contextlib import nullcontext
import os
import shlex
import subprocess
import uuid
from pathlib import Path

from app.config import get_settings
from app.services.pdbqt import validate_ligand_pdbqt, validate_receptor_pdbqt
from app.services.storage_reservations import managed_write_reservation


def obabel_command() -> list[str]:
    binary = get_settings().obabel_binary.strip() or "obabel"
    path = Path(binary)
    if path.exists():
        return [str(path)]
    return shlex.split(binary)


def _run_obabel(arguments: list[str], *, input_text: str | None = None, timeout_seconds: int | None = None) -> subprocess.CompletedProcess:
    timeout = timeout_seconds or get_settings().converter_timeout_seconds
    try:
        return subprocess.run(
            [*obabel_command(), *arguments],
            capture_output=True,
            text=True,
            timeout=timeout,
            input=input_text,
            shell=False,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Open Babel conversion exceeded {timeout} seconds") from None


def sdf_to_pdbqt(sdf_path: str) -> str:
    input_path = Path(sdf_path)
    output_path = input_path.with_suffix(".pdbqt")
    _convert_atomically(input_path, output_path, ["--gen3d"], validate_ligand_pdbqt, "ligand")
    return str(output_path)

def pdb_to_pdbqt(pdb_path: str) -> str:
    input_path = Path(pdb_path)
    output_path = input_path.with_suffix(".pdbqt")
    _convert_atomically(input_path, output_path, ["-xr", "-p"], validate_receptor_pdbqt, "receptor")
    return str(output_path)


def _convert_atomically(input_path: Path, output_path: Path, extra_arguments: list[str], validator, molecule_kind: str) -> None:
    settings = get_settings()
    temporary_path = output_path.with_name(f".{output_path.stem}.{uuid.uuid4().hex}.part.pdbqt")
    reservation = nullcontext()
    storage_root = getattr(settings, "storage_dir", None)
    if storage_root is not None:
        root = Path(storage_root).resolve()
        try:
            input_path.resolve().relative_to(root)
        except ValueError:
            # Standalone conversion callers may use an unmanaged scratch path;
            # application routes pass only owner-scoped files inside storage.
            pass
        else:
            try:
                estimated_bytes = max(1024**2, min(128 * 1024**2, input_path.stat().st_size * 2))
            except OSError:
                raise RuntimeError("Open Babel input is unavailable for storage estimation") from None
            reservation = managed_write_reservation(
                root, estimated_bytes, database_url=getattr(settings, "database_url", None),
                purpose=f"openbabel-{molecule_kind}-conversion",
            )
    try:
        with reservation:
            result = _run_obabel([str(input_path), "-O", str(temporary_path), *extra_arguments])
            if result.returncode != 0:
                raise RuntimeError(
                    f"Open Babel could not convert input to a valid {molecule_kind} PDBQT (exit code {result.returncode})"
                )
            if not temporary_path.is_file():
                raise RuntimeError(f"Open Babel did not produce a {molecule_kind} PDBQT output")
            validator(temporary_path)
            os.replace(temporary_path, output_path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise
