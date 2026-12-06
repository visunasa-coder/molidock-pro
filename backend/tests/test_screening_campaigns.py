import pytest

from app.services.screening_campaigns import (
    PreparedLigandRef,
    PreparedReceptorRef,
    ScreeningCursor,
    aggregate_screening_progress,
    estimate_screening_resources,
    plan_screening_page,
)


HASH_A = "a" * 64
HASH_B = "b" * 64


class InMemoryLibrary:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def list_prepared_page(self, *, owner_id, after_compound_id, limit):
        self.calls.append((owner_id, after_compound_id, limit))
        candidates = [row for row in self.rows if after_compound_id is None or row.compound_id > after_compound_id]
        return candidates[:limit]


def _targets():
    flags = dict(mechanism_reviewed=True, druggability_reviewed=True, structure_reviewed=True, researcher_approved=True)
    return [
        PreparedReceptorRef("target-a", "owner/target-a/receptor.pdbqt", HASH_A, **flags),
        PreparedReceptorRef("target-b", "owner/target-b/receptor.pdbqt", HASH_B, **flags),
    ]


def _library():
    return InMemoryLibrary([
        PreparedLigandRef(f"cmp-{index:03d}", f"owner/cmp-{index:03d}/ligand.pdbqt", HASH_A)
        for index in range(1, 4)
    ])


def test_campaign_pairs_are_lazy_paginated_and_idempotent():
    adapter = _library()
    cursor = None
    observed = []
    while True:
        page = plan_screening_page(adapter, owner_id="owner-1", targets=_targets(), page_size=2, cursor=cursor)
        assert len(page.pairs) <= 2
        observed.extend(page.pairs)
        cursor = page.next_cursor
        if cursor is None:
            break

    assert len(observed) == 6
    assert {(pair.target_id, pair.compound_id) for pair in observed} == {
        (target, f"cmp-{index:03d}")
        for target in ("target-a", "target-b")
        for index in range(1, 4)
    }
    assert len({pair.idempotency_key for pair in observed}) == 6
    assert all(owner == "owner-1" and 1 <= limit <= 2 for owner, _, limit in adapter.calls)


def test_campaign_refuses_targets_without_all_research_reviews():
    target = _targets()[0]
    unreviewed = PreparedReceptorRef(**{**target.__dict__, "druggability_reviewed": False})
    with pytest.raises(ValueError, match="druggability"):
        plan_screening_page(_library(), owner_id="owner-1", targets=[unreviewed], page_size=1)


def test_resource_estimation_enforces_budget_before_pair_generation():
    estimate = estimate_screening_resources(
        compound_count=4,
        target_count=2,
        seconds_per_pair=60,
        max_concurrent_jobs=2,
        cpu_per_job=2,
        max_wall_seconds=300,
        max_cpu_hours=0.3,
    )
    assert estimate.pair_count == 8
    assert estimate.estimated_wall_seconds == 240
    assert estimate.estimated_cpu_hours == pytest.approx(0.266667)
    with pytest.raises(ValueError, match="budget"):
        estimate_screening_resources(
            compound_count=1_000_000,
            target_count=4,
            seconds_per_pair=60,
            max_concurrent_jobs=16,
            cpu_per_job=4,
            max_wall_seconds=86_400,
            max_cpu_hours=100,
        )


def test_campaign_progress_keeps_partial_failures_and_uncreated_pairs_explicit():
    progress = aggregate_screening_progress(["completed", "failed", "queued"], planned_pairs=5)
    assert progress["completed"] == 1
    assert progress["failed"] == 1
    assert progress["queued"] == 1
    assert progress["not_generated"] == 2
    assert progress["progress_percent"] == 20.0
    assert progress["campaign_state"] == "running"


def test_campaign_progress_marks_terminal_failures_and_cancellations():
    failed = aggregate_screening_progress(["completed", "failed"], planned_pairs=2)
    canceled = aggregate_screening_progress(["completed", "canceled"], planned_pairs=2)
    successful = aggregate_screening_progress(["completed", "completed"], planned_pairs=2)
    assert failed["campaign_state"] == "completed_with_failures"
    assert canceled["campaign_state"] == "completed_with_failures"
    assert successful["campaign_state"] == "completed"


def test_campaign_rejects_invalid_cursor_and_prepared_input_hashes():
    with pytest.raises(ValueError, match="cursor"):
        plan_screening_page(_library(), owner_id="owner-1", targets=_targets(), cursor=ScreeningCursor(8), page_size=1)
    bad = PreparedLigandRef("cmp-001", "owner/cmp-001/ligand.pdbqt", "bad-hash")
    with pytest.raises(ValueError, match="SHA-256"):
        plan_screening_page(InMemoryLibrary([bad]), owner_id="owner-1", targets=_targets(), page_size=1)
