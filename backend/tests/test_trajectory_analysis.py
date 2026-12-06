import asyncio
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile

from app.config import Settings
from app.routers import trajectory as trajectory_router
from app.services import files as files_service
from app.services import trajectory_analysis as trajectory_service
from app.services.trajectory_analysis import TrajectoryAnalysisError, analyze_multimodel_pdb


def atom_line(serial, name, residue, residue_number, xyz, element):
    x, y, z = xyz
    return (
        f"ATOM  {serial:5d} {name:<4s} {residue:>3s} A{residue_number:4d}    "
        f"{x:8.3f}{y:8.3f}{z:8.3f}{1.0:6.2f}{0.0:6.2f}{'':10s}{element:>2s}"
    )


def pdb_model(number, atoms):
    return [f"MODEL     {number:4d}", *atoms, "ENDMDL"]


def save_trajectory(path: Path, frames):
    lines = []
    for index, frame in enumerate(frames, 1):
        lines.extend(pdb_model(index, frame))
    lines.append("END")
    path.write_text("\n".join(lines) + "\n", encoding="ascii")


def test_receptor_frame_metrics_are_not_aligned_away_and_identity_order_is_stable(tmp_path):
    ref_atoms = [
        atom_line(1, "CA", "GLY", 1, (0, 0, 0), "C"),
        atom_line(2, "O", "GLY", 1, (2, 0, 0), "O"),
        atom_line(3, "H", "GLY", 1, (4, 0, 0), "H"),
    ]
    moved_atoms = [
        atom_line(2, "O", "GLY", 1, (3, 0, 0), "O"),
        atom_line(1, "CA", "GLY", 1, (1, 0, 0), "C"),
        atom_line(3, "H", "GLY", 1, (5, 0, 0), "H"),
    ]
    path = tmp_path / "trajectory.pdb"
    save_trajectory(path, [ref_atoms, moved_atoms])

    result = analyze_multimodel_pdb(path)

    assert result["frame_count"] == 2
    assert result["heavy_atom_count"] == 2
    assert result["rmsd_to_first_frame_angstrom"] == [0.0, 1.0]
    assert result["rmsf_summary_angstrom"]["mean_per_atom"] == 0.5
    assert result["radius_of_gyration_angstrom"] == [1.0, 1.0]
    assert "No structural fitting" in result["coordinate_frame_policy"]


def test_kabsch_metrics_remove_rigid_body_motion_without_changing_raw_metrics(tmp_path):
    reference = [
        atom_line(1, "C1", "GLY", 1, (0, 0, 0), "C"),
        atom_line(2, "C2", "GLY", 1, (1, 0, 0), "C"),
        atom_line(3, "O1", "GLY", 1, (0, 1, 0), "O"),
        atom_line(4, "N1", "GLY", 1, (0, 0, 1), "N"),
    ]
    # A rigid 90-degree rotation around z followed by translation.
    moved = [
        atom_line(1, "C1", "GLY", 1, (5, -2, 4), "C"),
        atom_line(2, "C2", "GLY", 1, (5, -1, 4), "C"),
        atom_line(3, "O1", "GLY", 1, (4, -2, 4), "O"),
        atom_line(4, "N1", "GLY", 1, (5, -2, 5), "N"),
    ]
    path = tmp_path / "rigid-motion.pdb"
    save_trajectory(path, [reference, moved])

    result = analyze_multimodel_pdb(path)

    assert result["rmsd_to_first_frame_angstrom"][1] > 1.0
    assert result["aligned_rmsd_to_first_frame_angstrom"][1] == pytest.approx(0.0, abs=1e-5)
    assert result["aligned_rmsd_summary_angstrom"]["maximum"] == pytest.approx(0.0, abs=1e-5)
    assert result["aligned_rmsf_summary_angstrom"]["maximum"] == pytest.approx(0.0, abs=1e-5)
    assert "Kabsch" in result["method"]["aligned_rmsd"]


def test_parser_rejects_single_frame_malformed_and_atom_mismatched_trajectories(tmp_path):
    path = tmp_path / "one.pdb"
    save_trajectory(path, [[atom_line(1, "CA", "GLY", 1, (0, 0, 0), "C")]])
    with pytest.raises(TrajectoryAnalysisError, match="two complete"):
        analyze_multimodel_pdb(path)

    save_trajectory(path, [
        [atom_line(1, "CA", "GLY", 1, (0, 0, 0), "C")],
        [atom_line(1, "CA", "ALA", 1, (0, 0, 0), "C")],
    ])
    with pytest.raises(TrajectoryAnalysisError, match="identity mismatch"):
        analyze_multimodel_pdb(path)

    path.write_text("MODEL        1\nENDMDL\n", encoding="ascii")
    with pytest.raises(TrajectoryAnalysisError, match="Empty model"):
        analyze_multimodel_pdb(path)


def test_parser_rejects_nonfinite_and_alternate_location_coordinates(tmp_path):
    path = tmp_path / "bad.pdb"
    good = atom_line(1, "CA", "GLY", 1, (0, 0, 0), "C")
    nan = atom_line(1, "CA", "GLY", 1, (float("nan"), 0, 0), "C")
    save_trajectory(path, [[good], [nan]])
    with pytest.raises(TrajectoryAnalysisError, match="Nonfinite"):
        analyze_multimodel_pdb(path)

    altloc_line = good[:16] + "A" + good[17:]
    save_trajectory(path, [[good], [altloc_line]])
    with pytest.raises(TrajectoryAnalysisError, match="Alternate-location"):
        analyze_multimodel_pdb(path)


def test_parser_enforces_total_atom_frame_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(trajectory_service, "MAX_TOTAL_ATOM_RECORDS", 3)
    path = tmp_path / "too-many.pdb"
    frame = [
        atom_line(1, "CA", "GLY", 1, (0, 0, 0), "C"),
        atom_line(2, "O", "GLY", 1, (2, 0, 0), "O"),
    ]
    save_trajectory(path, [frame, frame])
    with pytest.raises(TrajectoryAnalysisError, match="total atom-record limit"):
        analyze_multimodel_pdb(path)


def test_upload_route_returns_hash_metrics_and_owner_scoped_retrieval(tmp_path, monkeypatch):
    settings = Settings(storage_dir=tmp_path / "storage", database_url="")
    monkeypatch.setattr(trajectory_router, "get_settings", lambda: settings)
    monkeypatch.setattr(files_service, "get_settings", lambda: settings)
    source = "\n".join(pdb_model(1, [atom_line(1, "CA", "GLY", 1, (0, 0, 0), "C")]) + pdb_model(2, [atom_line(1, "CA", "GLY", 1, (0.5, 0, 0), "C")])) + "\n"
    upload = UploadFile(filename="frames.pdb", file=BytesIO(source.encode("ascii")))

    result = asyncio.run(trajectory_router.analyze_trajectory(upload, user=SimpleNamespace(id=7)))

    assert result["execution_status"] == "analysis_completed"
    assert result["input_sha256"]
    assert result["rmsd_to_first_frame_angstrom"] == [0.0, 0.5]
    assert Path(trajectory_router.download_trajectory(result["trajectory_id"], user=SimpleNamespace(id=7)).path).exists()
    with pytest.raises(HTTPException) as error:
        trajectory_router.download_trajectory(result["trajectory_id"], user=SimpleNamespace(id=8))
    assert error.value.status_code == 404


def test_invalid_upload_is_not_retained(tmp_path, monkeypatch):
    settings = Settings(storage_dir=tmp_path / "storage", database_url="")
    monkeypatch.setattr(trajectory_router, "get_settings", lambda: settings)
    monkeypatch.setattr(files_service, "get_settings", lambda: settings)
    upload = UploadFile(filename="bad.pdb", file=BytesIO(b"not a trajectory"))
    with pytest.raises(HTTPException) as error:
        asyncio.run(trajectory_router.analyze_trajectory(upload, user=SimpleNamespace(id=7)))
    assert error.value.status_code == 422
    assert not list((settings.storage_dir / "uploads").rglob("*.pdb"))
