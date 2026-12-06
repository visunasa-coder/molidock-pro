import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.database import Base
from app.models import DockingJob, JobStatus, User
from app.services import docking as docking_service
from app.services.docking import (
    Atom,
    DockingDependencyError,
    DockingCancelledError,
    DockingPipeline,
    ProcessLocalJobLimiter,
    cancel_running_process,
    clear_job_cancellation,
    classify_contact,
    find_contacts,
    parse_atoms,
    parse_vina_modes,
    parse_vina_version,
    derive_vina_seed,
)
from app.services.reports import generate_reports


def test_parse_vina_modes() -> None:
    log = """
-----+------------+----------+----------
mode | affinity   | dist from best mode
     | (kcal/mol) | rmsd l.b.| rmsd u.b.
   1       -8.7      0.000      0.000
   2       -7.9      1.312      2.108
"""
    modes = parse_vina_modes(log)
    assert modes[0]["mode"] == 1
    assert modes[0]["affinity_kcal_mol"] == -8.7
    assert modes[1]["rmsd_ub"] == 2.108


def test_parse_vina_modes_discards_nonfinite_numeric_overflow() -> None:
    overflowing_number = "9" * 400
    log = f"  1       -8.7      0.000      0.000\n  2       {overflowing_number}      0.000      0.000\n"

    modes = parse_vina_modes(log)

    assert len(modes) == 1
    assert modes[0]["affinity_kcal_mol"] == -8.7


def test_parse_vina_version_only_accepts_recognized_engine_banner() -> None:
    assert parse_vina_version("AutoDock Vina v1.2.7\n") == "1.2.7"
    assert parse_vina_version("unrelated tool v9.9.9\n") is None


def test_parse_atoms_discards_nonfinite_coordinates(tmp_path) -> None:
    receptor = tmp_path / "nonfinite-receptor.pdb"

    def atom(serial: int, x: float, y: float, z: float) -> str:
        return (
            f"ATOM  {serial:5d}  C   LIG A   1    "
            f"{x:8.3f}{y:8.3f}{z:8.3f}  0.00  0.00     0.000 C"
        )

    receptor.write_text(
        "\n".join(
            [
                atom(1, 0.0, 1.0, 2.0),
                atom(2, float("nan"), 1.0, 2.0),
                atom(3, 0.0, float("inf"), 2.0),
            ]
        ),
        encoding="utf-8",
    )

    parsed = parse_atoms(receptor)

    assert len(parsed) == 1
    assert (parsed[0].x, parsed[0].y, parsed[0].z) == (0.0, 1.0, 2.0)


def test_vina_seed_is_stable_for_a_job_and_bound_to_its_inputs() -> None:
    payload = {"protein_sha256": "protein-digest", "ligand_sha256": "ligand-digest"}
    seed = derive_vina_seed("same-job", payload)

    assert seed == derive_vina_seed("same-job", payload)
    assert seed != derive_vina_seed("different-job", payload)
    assert 1 <= seed <= 2_147_483_647


def test_vina_execution_passes_configured_seed_to_cli(tmp_path, monkeypatch) -> None:
    receptor = tmp_path / "receptor.pdbqt"
    ligand = tmp_path / "ligand.pdbqt"
    receptor.write_text("receptor", encoding="utf-8")
    ligand.write_text("ligand", encoding="utf-8")
    pipeline = DockingPipeline(SimpleNamespace(vina_binary="vina", max_parallel_cpu=2, storage_dir=tmp_path))
    import app.services.engine_registry as engine_registry
    monkeypatch.setattr(engine_registry, "_probe", lambda *_args, **_kwargs: {
        "available": True, "version": "AutoDock Vina v1.2.7"
    })
    observed = {}

    def fake_run(command, _label):
        observed["command"] = command
        Path(command[command.index("--out") + 1]).write_text("pose", encoding="utf-8")
        return SimpleNamespace(stdout="AutoDock Vina v1.2.7", stderr="")

    monkeypatch.setattr(pipeline, "_run_command", fake_run)
    payload = {
        "box": {
            "center_x": 1,
            "center_y": 2,
            "center_z": 3,
            "size_x": 20,
            "size_y": 20,
            "size_z": 20,
            "exhaustiveness": 8,
            "num_modes": 5,
        },
        "cpu": 2,
        "seed": 271828,
    }

    result = pipeline._run_vina(
        receptor,
        ligand,
        tmp_path / "pose.pdbqt",
        tmp_path / "vina.log",
        payload,
    )

    command = observed["command"]
    assert command[command.index("--seed") + 1] == "271828"
    assert result["version"] == "1.2.7"


def test_storage_path_resolution_supports_storage_relative_and_cwd_relative_paths(tmp_path, monkeypatch) -> None:
    storage = tmp_path / "Moli Dock Ω"
    receptor = storage / "jobs" / "job-1" / "inputs" / "receptor.pdbqt"
    receptor.parent.mkdir(parents=True)
    receptor.write_text("prepared", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    pipeline = DockingPipeline(SimpleNamespace(storage_dir=storage))

    cwd_relative = pipeline._resolve_storage_path(Path("Moli Dock Ω/jobs/job-1/inputs/receptor.pdbqt"), "receptor", must_exist=True)
    storage_relative = pipeline._resolve_storage_path(Path("jobs/job-1/inputs/receptor.pdbqt"), "receptor", must_exist=True)

    assert cwd_relative == receptor.resolve()
    assert storage_relative == receptor.resolve()


def test_wsl_file_argument_translation_preserves_spaces_unicode_and_argument_boundaries() -> None:
    command = [
        "wsl.exe", "-e", "/mnt/c/engines/vina",
        "--receptor", "C:\\Users\\VISHAL M\\Research Ω\\receptor file.pdbqt",
        "--ligand", "D:\\Data Set\\ligand.pdbqt",
        "--out", "C:\\Users\\VISHAL M\\Research Ω\\pose file.pdbqt",
    ]

    translated = DockingPipeline._adapt_wsl_file_arguments(command)

    assert translated[translated.index("--receptor") + 1] == "/mnt/c/Users/VISHAL M/Research Ω/receptor file.pdbqt"
    assert translated[translated.index("--ligand") + 1] == "/mnt/d/Data Set/ligand.pdbqt"
    assert translated[translated.index("--out") + 1] == "/mnt/c/Users/VISHAL M/Research Ω/pose file.pdbqt"
    assert len(translated) == len(command)


@pytest.mark.parametrize("path", ["storage\\jobs\\job-1\\receptor.pdbqt", "relative receptor.pdbqt", "/tmp/receptor.pdbqt"])
def test_wsl_file_argument_translation_rejects_non_windows_absolute_paths(path) -> None:
    command = ["wsl.exe", "-e", "/mnt/c/engines/vina", "--receptor", path]
    with pytest.raises(ValueError, match="absolute Windows file paths"):
        DockingPipeline._adapt_wsl_file_arguments(command)


def test_wsl_file_argument_translation_rejects_missing_operand() -> None:
    with pytest.raises(ValueError, match="absolute path operand"):
        DockingPipeline._adapt_wsl_file_arguments(["wsl.exe", "-e", "/mnt/c/vina", "--receptor"])


def test_vina_native_command_receives_resolved_absolute_paths_and_refuses_overwrite(tmp_path, monkeypatch) -> None:
    receptor = tmp_path / "receptor.pdbqt"
    ligand = tmp_path / "ligand.pdbqt"
    receptor.write_text("receptor", encoding="utf-8")
    ligand.write_text("ligand", encoding="utf-8")
    (tmp_path / "out").mkdir()
    pipeline = DockingPipeline(SimpleNamespace(vina_binary="vina", max_parallel_cpu=1, storage_dir=tmp_path))
    import app.services.engine_registry as engine_registry
    monkeypatch.setattr(engine_registry, "_probe", lambda *_args, **_kwargs: {"available": True, "version": "AutoDock Vina v1.2.7"})
    commands = []

    def fake_run(command, _label):
        commands.append(command)
        Path(command[command.index("--out") + 1]).write_text("pose", encoding="utf-8")
        return SimpleNamespace(stdout="AutoDock Vina v1.2.7", stderr="")

    monkeypatch.setattr(pipeline, "_run_command", fake_run)
    payload = {"box": {"center_x": 0, "center_y": 0, "center_z": 0, "size_x": 20, "size_y": 20, "size_z": 20, "exhaustiveness": 1, "num_modes": 1}, "seed": 569917423}
    pipeline._run_vina(receptor, ligand, tmp_path / "out" / "pose.pdbqt", tmp_path / "out" / "vina.log", payload)
    command = commands[0]
    assert Path(command[command.index("--receptor") + 1]).is_absolute()
    assert Path(command[command.index("--ligand") + 1]).is_absolute()
    assert Path(command[command.index("--out") + 1]).is_absolute()

    with pytest.raises(ValueError, match="already exists"):
        pipeline._run_vina(receptor, ligand, tmp_path / "out" / "pose.pdbqt", tmp_path / "out" / "another.log", payload)


def test_vina_path_resolution_rejects_missing_and_outside_storage_inputs(tmp_path) -> None:
    pipeline = DockingPipeline(SimpleNamespace(vina_binary="vina", storage_dir=tmp_path))
    with pytest.raises(ValueError, match="missing, not a regular file, or unreadable"):
        pipeline._resolve_storage_path(tmp_path / "missing.pdbqt", "receptor", must_exist=True)
    outside = tmp_path.parent / "outside-receptor.pdbqt"
    outside.write_text("prepared", encoding="utf-8")
    try:
        with pytest.raises(ValueError, match="outside configured application storage"):
            pipeline._resolve_storage_path(outside, "receptor", must_exist=True)
    finally:
        outside.unlink()


def test_job_input_resolution_enforces_owned_storage_scopes(tmp_path) -> None:
    pipeline = DockingPipeline(SimpleNamespace(storage_dir=tmp_path))
    work_dir = tmp_path / "jobs" / "job-1"
    receptor = work_dir / "inputs" / "receptor.pdbqt"
    receptor.parent.mkdir(parents=True)
    receptor.write_text("prepared", encoding="utf-8")
    job = SimpleNamespace(work_dir=str(work_dir), user_id=42)

    assert pipeline._resolve_job_input(job, receptor, "receptor") == receptor.resolve()
    other_user_input = tmp_path / "users" / "99" / "blind-docking" / "receptor.pdbqt"
    other_user_input.parent.mkdir(parents=True)
    other_user_input.write_text("prepared", encoding="utf-8")
    with pytest.raises(ValueError, match="not in an approved job-owned storage area"):
        pipeline._resolve_job_input(job, other_user_input, "receptor")


def test_prevalidated_pdbqt_inputs_use_copy_validation_without_rdkit(tmp_path) -> None:
    storage = tmp_path / "storage"
    job_dir = storage / "jobs" / "prepared-only"
    input_dir = job_dir / "inputs"
    input_dir.mkdir(parents=True)
    receptor = input_dir / "receptor.pdbqt"
    ligand = input_dir / "ligand.pdbqt"
    receptor.write_text(
        "ATOM      1  C1  ALA A   1       0.000   0.000   0.000  0.00  0.00     0.000 C\n",
        encoding="utf-8",
    )
    ligand.write_text(
        "ROOT\n"
        "ATOM      1  C1  LIG A   1       0.000   0.000   0.000  0.00  0.00    +0.000 C\n"
        "ATOM      2  C2  LIG A   1       1.500   0.000   0.000  0.00  0.00    +0.000 C\n"
        "ENDROOT\nTORSDOF 0\n",
        encoding="utf-8",
    )
    pipeline = DockingPipeline(SimpleNamespace(storage_dir=storage, obabel_binary="obabel"))
    prepared = job_dir / "prepared"
    prepared.mkdir()
    warnings = []

    receptor_output = pipeline._prepare_receptor(receptor, prepared, warnings)
    ligand_output = pipeline._prepare_ligand(ligand, prepared, warnings)

    assert receptor_output.read_bytes() == receptor.read_bytes()
    assert ligand_output.read_bytes() == ligand.read_bytes()
    assert not warnings
    assert pipeline._ligand_preparation_provenance["method"] == "validated supplied PDBQT"


def test_vina_output_requires_existing_writable_parent(tmp_path, monkeypatch) -> None:
    pipeline = DockingPipeline(SimpleNamespace(storage_dir=tmp_path))
    missing_parent = tmp_path / "missing" / "pose.pdbqt"
    with pytest.raises(ValueError, match="parent directory is missing"):
        pipeline._resolve_output_path(missing_parent, "pose output")
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    monkeypatch.setattr(docking_service.os, "access", lambda *_args: False)
    with pytest.raises(ValueError, match="not writable"):
        pipeline._resolve_output_path(output_dir / "pose.pdbqt", "pose output")


def test_find_contacts_returns_coordinates_from_parsed_atoms(tmp_path) -> None:
    def atom(serial: int, atom_name: str, residue: str, x: float, y: float, z: float) -> str:
        return (
            f"ATOM  {serial:5d} {atom_name:>4s} {residue:>3s} A   1    "
            f"{x:8.3f}{y:8.3f}{z:8.3f}  0.00  0.00          {atom_name[0]:>2s}"
        )

    receptor = tmp_path / "receptor.pdb"
    pose = tmp_path / "pose.pdbqt"
    receptor.write_text(atom(1, "O", "SER", 1.0, 2.0, 3.0), encoding="utf-8")
    pose.write_text(atom(1, "N", "LIG", 2.0, 2.0, 3.0), encoding="utf-8")

    contacts = find_contacts(receptor, pose)

    assert len(contacts) == 1
    assert contacts[0]["distance_angstrom"] == 1.0
    assert contacts[0]["ligand_coordinates"] == {"x": 2.0, "y": 2.0, "z": 3.0}
    assert contacts[0]["receptor_coordinates"] == {"x": 1.0, "y": 2.0, "z": 3.0}
    assert contacts[0]["steric_clash_candidate"] is True
    assert contacts[0]["interaction_type"] == "possible_hbond"
    assert contacts[0]["interaction_evidence"]["status"] == "provisional"
    assert contacts[0]["interaction_evidence"]["donor_acceptor_angle_evaluated"] is False


def test_vina_pose_models_are_isolated_for_contact_analysis(tmp_path) -> None:
    def atom(serial: int, atom_name: str, residue: str, x: float, y: float, z: float, element: str) -> str:
        return (
            f"ATOM  {serial:5d} {atom_name:>4s} {residue:>3s} A   1    "
            f"{x:8.3f}{y:8.3f}{z:8.3f}  0.00  0.00          {element:>2s}"
        )

    receptor = tmp_path / "receptor.pdb"
    pose = tmp_path / "poses.pdbqt"
    receptor.write_text(atom(1, "O", "SER", 1.0, 2.0, 3.0, "O"), encoding="utf-8")
    pose.write_text("\n".join([
        "MODEL 1", atom(1, "N", "LIG", 2.0, 2.0, 3.0, "N"), "ENDMDL",
        "MODEL 2", atom(1, "N", "LIG", 20.0, 20.0, 20.0, "N"), "ENDMDL",
    ]), encoding="utf-8")

    first = find_contacts(receptor, pose, pose_index=0)
    second = find_contacts(receptor, pose, pose_index=1)
    assert len(first) == 1 and first[0]["distance_angstrom"] == 1.0
    assert second == []
    assert docking_service.count_pose_models(pose) == 2


def test_steric_clash_flag_is_conservative_and_separate_from_interaction_type():
    from app.services.docking import _steric_clash_candidate

    ligand_donor = Atom("N1", "LIG", "-", "0", "N", 0, 0, 0, "N")
    receptor_acceptor = Atom("O", "SER", "A", "10", "O", 0, 0, 0)
    receptor_donor = Atom("N", "SER", "A", "10", "N", 0, 0, 0)

    assert classify_contact(ligand_donor, receptor_acceptor, 2.8) == "possible_hbond"
    assert _steric_clash_candidate(ligand_donor, receptor_acceptor, 2.8) is False
    assert classify_contact(ligand_donor, receptor_donor, 3.1) != "possible_hbond"
    assert _steric_clash_candidate(ligand_donor, receptor_acceptor, 1.9) is True
    assert _steric_clash_candidate(
        Atom("X", "LIG", "-", "0", "X", 0, 0, 0), receptor_acceptor, 0.5
    ) is False


def test_interaction_candidates_use_donor_acceptor_roles():
    ligand_acceptor = Atom("O1", "LIG", "-", "0", "O", 0, 0, 0, "OA", -0.5)
    serine_donor = Atom("OG", "SER", "A", "10", "O", 0, 0, 0)
    aspartate_acceptor = Atom("OD1", "ASP", "A", "25", "O", 0, 0, 0)

    assert classify_contact(ligand_acceptor, serine_donor, 3.1) == "possible_hbond"
    assert classify_contact(ligand_acceptor, aspartate_acceptor, 3.1) == "polar_or_vdw_contact"


def test_opposite_formal_group_candidates_are_labeled_as_ionic_geometry():
    ligand_carboxylate_oxygen = Atom("O1", "LIG", "-", "0", "O", 0, 0, 0, "OA", -0.55)
    lysine_ammonium = Atom("NZ", "LYS", "A", "40", "N", 0, 0, 0)
    aspartate_carboxylate = Atom("OD2", "ASP", "A", "25", "O", 0, 0, 0)

    assert classify_contact(ligand_carboxylate_oxygen, lysine_ammonium, 3.8) == "ionic_interaction_candidate"
    assert classify_contact(ligand_carboxylate_oxygen, aspartate_carboxylate, 3.1) != "ionic_interaction_candidate"


def test_running_docking_subprocess_can_be_canceled_by_job_id() -> None:
    job_id = "test-cancel-running-command"
    pipeline = DockingPipeline(SimpleNamespace(job_timeout_seconds=30))
    pipeline.job_id = job_id
    errors = []

    def run_long_command() -> None:
        try:
            pipeline._run_command(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                "cancellation test command",
            )
        except Exception as exc:
            errors.append(exc)

    worker = threading.Thread(target=run_long_command)
    worker.start()
    canceled = False
    deadline = time.monotonic() + 5
    try:
        while time.monotonic() < deadline and worker.is_alive():
            if cancel_running_process(job_id):
                canceled = True
                break
            time.sleep(0.01)
        assert canceled, "The subprocess was not registered for cancellation in time"
        worker.join(timeout=5)
        assert not worker.is_alive()
        assert len(errors) == 1
        assert isinstance(errors[0], DockingCancelledError)
        assert job_id not in docking_service._RUNNING_PROCESSES
    finally:
        if worker.is_alive():
            cancel_running_process(job_id)
            worker.join(timeout=5)
        clear_job_cancellation(job_id)


def test_process_local_job_limiter_keeps_waiting_job_unclaimed_until_slot_opens() -> None:
    limiter = ProcessLocalJobLimiter()
    first_entered = threading.Event()
    release_first = threading.Event()
    second_entered = threading.Event()

    def first_job() -> None:
        with limiter.slot(1):
            first_entered.set()
            assert release_first.wait(timeout=5)

    def second_job() -> None:
        with limiter.slot(1):
            second_entered.set()

    first = threading.Thread(target=first_job)
    second = threading.Thread(target=second_job)
    first.start()
    try:
        assert first_entered.wait(timeout=5)
        second.start()
        assert not second_entered.wait(timeout=0.1)
        release_first.set()
        assert second_entered.wait(timeout=5)
    finally:
        release_first.set()
        first.join(timeout=5)
        if second.ident is not None:
            second.join(timeout=5)
    assert not first.is_alive()
    assert not second.is_alive()


def test_canceled_worker_exception_persists_canceled_state(monkeypatch, tmp_path) -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        user = User(email="dock-cancel-worker@example.org", password_hash="hashed")
        db.add(user)
        db.commit()
        job = DockingJob(
            user_id=user.id,
            protein_name="Target",
            ligand_name="Ligand",
            work_dir="/test/canceled-worker",
            status=JobStatus.queued,
        )
        db.add(job)
        db.commit()
        job_id = job.id

    monkeypatch.setattr(docking_service, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(
        docking_service,
        "get_settings",
        lambda: SimpleNamespace(max_concurrent_docking_jobs=1, storage_dir=tmp_path, database_url="", job_timeout_seconds=60),
    )

    class CanceledPipeline:
        def run(self, _job):
            raise DockingCancelledError("process was terminated")

    monkeypatch.setattr(docking_service, "DockingPipeline", lambda _settings: CanceledPipeline())
    monkeypatch.setattr(docking_service, "job_cancellation_requested", lambda _job_id: True)
    monkeypatch.setattr(docking_service, "reserve_managed_write", lambda *_args, **_kwargs: "test-storage-reservation")
    monkeypatch.setattr(docking_service, "release_managed_write", lambda _reservation_id: None)
    monkeypatch.setattr(docking_service, "require_admission", lambda *_args, **_kwargs: {
        "admitted": True, "cpu_threads": 1, "memory_limit_bytes": 1024**3,
    })

    docking_service.execute_docking_job(job_id)

    with Session(engine) as db:
        persisted = db.get(DockingJob, job_id)
        assert persisted.status is JobStatus.canceled
        assert persisted.error_message == ""
    engine.dispose()


def test_missing_vina_never_generates_synthetic_affinity_even_when_legacy_flag_is_set(tmp_path, monkeypatch) -> None:
    import app.services.engine_registry as engine_registry
    monkeypatch.setattr(engine_registry, "_probe", lambda *_args, **_kwargs: {"available": False})
    monkeypatch.setattr(engine_registry, "_find_pinned_wsl_vina", lambda: None)
    pipeline = DockingPipeline(SimpleNamespace(
        vina_binary=str(tmp_path / "missing-vina.exe"),
        allow_demo_docking=True,
    ))
    pose_path = tmp_path / "pose.pdbqt"
    log_path = tmp_path / "vina.log"

    with pytest.raises(DockingDependencyError, match="No docking result was generated"):
        pipeline._run_vina(
            tmp_path / "receptor.pdbqt",
            tmp_path / "ligand.pdbqt",
            pose_path,
            log_path,
            {},
        )

    assert not pose_path.exists()
    assert not log_path.exists()


def test_docking_result_records_input_hashes_and_execution_parameters(tmp_path, monkeypatch) -> None:
    pipeline = DockingPipeline(SimpleNamespace(storage_dir=tmp_path, database_url=""))
    work_dir = tmp_path / "work"
    input_dir = work_dir / "inputs"
    input_dir.mkdir(parents=True)
    receptor = input_dir / "receptor.pdbqt"
    ligand = input_dir / "ligand.pdbqt"
    receptor.write_text("receptor", encoding="utf-8")
    ligand.write_text("ligand", encoding="utf-8")
    box = {
        "center_x": 1.0,
        "center_y": 2.0,
        "center_z": 3.0,
        "size_x": 20.0,
        "size_y": 20.0,
        "size_z": 20.0,
        "exhaustiveness": 16,
        "num_modes": 10,
    }

    monkeypatch.setattr(pipeline, "_prepare_receptor", lambda *_args: receptor)
    monkeypatch.setattr(pipeline, "_prepare_ligand", lambda *_args: ligand)

    observed_seeds = []

    def fake_vina(_receptor, _ligand, pose_path, log_path, payload):
        observed_seeds.append(payload["seed"])
        pose_path.write_text("pose", encoding="utf-8")
        log_path.write_text("   1       -7.5      0.000      0.000\n", encoding="utf-8")
        return {"engine": "AutoDock Vina", "version": "1.2.7", "cpu": 2}

    monkeypatch.setattr(pipeline, "_run_vina", fake_vina)
    monkeypatch.setattr(docking_service, "find_contacts", lambda *_args, **_kwargs: [])
    job = DockingJob(
        id="test-job",
        user_id=1,
        protein_name="Target",
        ligand_name="Ligand",
        status=JobStatus.running,
        work_dir=str(work_dir),
        input_json={
            "protein_path": str(receptor),
            "protein_sha256": "protein-hash",
            "ligand_path": str(ligand),
            "ligand_sha256": "ligand-hash",
            "box": box,
            "cpu": 2,
        },
    )

    result = pipeline.run(job)

    assert result["provenance"]["input_sha256"] == {
        "protein": "protein-hash",
        "ligand": "ligand-hash",
    }
    seed = derive_vina_seed(job.id, job.input_json)
    assert observed_seeds == [seed]
    assert result["provenance"]["parameters"] == {**box, "cpu": 2, "seed": seed}
    assert result["provenance"]["software"] == {"engine": "AutoDock Vina", "version": "1.2.7"}
    assert Path(result["result_json_path"]).is_file()
    report = Path(result["report_path"]).read_text(encoding="utf-8")
    assert "Protein input SHA-256: protein-hash" in report
    assert "Ligand input SHA-256: ligand-hash" in report
    assert "Grid center (A): 1.0, 2.0, 3.0" in report
    assert "CPU allocation: 2" in report
    assert f"Vina random seed: {seed}" in report
    assert "Engine version: 1.2.7" in report


def test_docking_markdown_report_escapes_untrusted_labels_and_warnings(tmp_path) -> None:
    job = SimpleNamespace(
        id="report-test",
        ligand_name="Ligand\n## Injected <script>",
        protein_name="Target | alternate cell",
        status=JobStatus.completed,
    )
    result = {
        "modes": [],
        "contacts": [{
            "residue": "GLY|##Injected",
            "chain": "A",
            "residue_number": "1",
            "ligand_atom": "C|X",
            "receptor_atom": "N",
            "distance_angstrom": 2.8,
            "interaction_type": "possible_hbond",
        }],
        "warnings": ["Warning\n## Injected <img src=x>"],
    }
    report_path = tmp_path / "report.md"
    json_path = tmp_path / "result.json"

    generate_reports(job, result, report_path, json_path, storage_settings=SimpleNamespace(storage_dir=tmp_path, database_url=""))
    report = report_path.read_text(encoding="utf-8")

    assert "\n## Injected" not in report
    assert "<script>" not in report
    assert "<img" not in report
    assert "\\|" in report
    assert json.loads(json_path.read_text(encoding="utf-8")) == result


def test_successful_pipeline_report_uses_terminal_completed_status(tmp_path) -> None:
    job = SimpleNamespace(
        id="report-completed-test",
        ligand_name="ligand.pdbqt",
        protein_name="receptor.pdbqt",
        status=JobStatus.running,
    )
    report_path = tmp_path / "report.md"
    json_path = tmp_path / "result.json"

    generate_reports(job, {"modes": [], "contacts": [], "warnings": []}, report_path, json_path,
                     result_status="completed", storage_settings=SimpleNamespace(storage_dir=tmp_path, database_url=""))

    assert "- Status: completed" in report_path.read_text(encoding="utf-8")
    assert "- Status: running" not in report_path.read_text(encoding="utf-8")

