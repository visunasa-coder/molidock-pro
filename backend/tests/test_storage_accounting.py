from pathlib import Path

from app.services import storage_accounting


def test_storage_snapshot_counts_regular_files_by_workspace_and_respects_budget(tmp_path, monkeypatch):
    root = tmp_path / "managed"
    (root / "jobs" / "job-1").mkdir(parents=True)
    (root / "users" / "7").mkdir(parents=True)
    (root / "jobs" / "job-1" / "result.sdf").write_bytes(b"abcd")
    (root / "users" / "7" / "input.pdb").write_bytes(b"123456")
    monkeypatch.setattr(storage_accounting.shutil, "disk_usage", lambda _: type("Disk", (), {"free": 200 * 1024**3, "total": 200 * 1024**3})())
    snapshot = storage_accounting.storage_snapshot(root)
    assert snapshot["managed_bytes"] == 10
    assert snapshot["managed_file_count"] == 2
    assert snapshot["by_category_bytes"] == {"jobs": 4, "users": 6}
    assert snapshot["effective_admission_headroom_bytes"] == storage_accounting.AUTHORIZED_ADDITIONAL_BYTES - 10
    assert storage_accounting.require_storage_capacity(root, 10)["admitted"] is True


def test_storage_snapshot_does_not_follow_symlink_files_or_directories(tmp_path, monkeypatch):
    root = tmp_path / "managed"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.bin").write_bytes(b"private")
    try:
        (root / "outside-link").symlink_to(outside, target_is_directory=True)
        (root / "file-link").symlink_to(outside / "private.bin")
    except OSError:
        import pytest
        pytest.skip("Symbolic-link creation is unavailable in this Windows environment")
    monkeypatch.setattr(storage_accounting.shutil, "disk_usage", lambda _: type("Disk", (), {"free": 200 * 1024**3, "total": 200 * 1024**3})())
    snapshot = storage_accounting.storage_snapshot(root)
    assert snapshot["managed_bytes"] == 0
    assert snapshot["managed_file_count"] == 0


def test_storage_headroom_subtracts_persisted_reservations(tmp_path, monkeypatch):
    root = tmp_path / "managed"
    root.mkdir()
    monkeypatch.setattr(storage_accounting, "_active_storage_reservations", lambda _database_url: 12)
    monkeypatch.setattr(storage_accounting.shutil, "disk_usage", lambda _: type("Disk", (), {"free": 200 * 1024**3, "total": 250 * 1024**3})())
    snapshot = storage_accounting.storage_snapshot(root, database_url="sqlite:///isolated.db")
    assert snapshot["reserved_bytes"] == 12
    assert snapshot["accounted_bytes"] == 12
    assert snapshot["effective_admission_headroom_bytes"] == storage_accounting.AUTHORIZED_ADDITIONAL_BYTES - 12


def test_operation_specific_admission_allows_bounded_work_below_50_gib(tmp_path, monkeypatch):
    root = tmp_path / "managed"
    monkeypatch.setattr(storage_accounting.shutil, "disk_usage", lambda _: type("Disk", (), {"free": 25 * 1024**3, "total": 100 * 1024**3})())
    bounded = storage_accounting.require_storage_capacity(root, 10 * 1024**2, operation="bounded_online_retrieval")
    focused = storage_accounting.require_storage_capacity(root, 400 * 1024**2, operation="focused_regression_tests")
    default = storage_accounting.require_storage_capacity(root, 10 * 1024**2)
    heavy = storage_accounting.require_storage_capacity(root, 10 * 1024**2, operation="heavy_scientific_computation")
    assert bounded["admitted"] is True and bounded["minimum_free_reserve_bytes"] == 20 * 1024**3
    assert focused["admitted"] is True
    assert default["admitted"] is False
    assert heavy["admitted"] is False


def test_operation_specific_admission_enforces_quota_and_unknown_class(tmp_path, monkeypatch):
    root = tmp_path / "managed"
    monkeypatch.setattr(storage_accounting.shutil, "disk_usage", lambda _: type("Disk", (), {"free": 100 * 1024**3, "total": 200 * 1024**3})())
    too_large = storage_accounting.require_storage_capacity(root, 101 * 1024**2, operation="bounded_online_retrieval")
    unknown = storage_accounting.require_storage_capacity(root, 1, operation="not_a_policy")
    assert too_large["admitted"] is False and too_large["reason"] == "operation_storage_limit_exceeded"
    assert unknown["admitted"] is False and unknown["reason"] == "unknown_storage_operation"
