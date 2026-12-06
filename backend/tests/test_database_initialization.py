import asyncio
import os
from pathlib import Path
import subprocess
import sqlite3
import sys

import pytest
from decimal import Decimal
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text

from app.database import Base
from app.init_db import create_new_test_schema
import app.models  # noqa: F401  Ensure migration metadata is fully registered.
from app.models import ResearchAIRequest, ResearchEvidence, ResearchExperimentPlan, ResearchHypothesis, ResearchMessage, ResearchReport, ResearchSession, User
from app import main


def test_explicit_initializer_creates_all_registered_tables(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{(tmp_path / 'fresh.sqlite').as_posix()}")
    try:
        created = create_new_test_schema(engine, "development")
        assert {"users", "docking_jobs", "vaccine_projects", "rdplmi_records", "compound_records", "stripe_webhook_events"} <= set(created)
        assert set(inspect(engine).get_table_names()) == set(created)
    finally:
        engine.dispose()


def test_initializer_refuses_existing_database_without_changing_it(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{(tmp_path / 'existing.sqlite').as_posix()}")
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE keep_me (value TEXT NOT NULL)"))
            connection.execute(text("INSERT INTO keep_me (value) VALUES ('preserved')"))

        with pytest.raises(RuntimeError, match="non-empty database"):
            create_new_test_schema(engine, "development")

        with engine.connect() as connection:
            assert connection.execute(text("SELECT value FROM keep_me")).scalar_one() == "preserved"
        assert inspect(engine).get_table_names() == ["keep_me"]
    finally:
        engine.dispose()


def test_initializer_refuses_production_even_when_database_is_empty(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{(tmp_path / 'production.sqlite').as_posix()}")
    try:
        with pytest.raises(RuntimeError, match="production"):
            create_new_test_schema(engine, "production")
        assert inspect(engine).get_table_names() == []
    finally:
        engine.dispose()


def test_application_startup_only_prepares_storage(tmp_path: Path, monkeypatch) -> None:
    storage = tmp_path / "startup-storage"
    monkeypatch.setattr(main.settings, "storage_dir", storage)

    async def run_lifespan() -> None:
        async with main.app.router.lifespan_context(main.app):
            pass

    asyncio.run(run_lifespan())
    assert storage.is_dir()


def _initializer_environment(database_path: Path, storage_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "DATABASE_URL": f"sqlite:///{database_path.as_posix()}",
            "ENVIRONMENT": "development",
            "STORAGE_DIR": str(storage_path),
            "SECRET_KEY": "migration-test-key-that-is-long-enough",
        }
    )
    return env


def test_initializer_upgrades_a_fresh_sqlite_database_to_alembic_head(tmp_path: Path) -> None:
    database_path = tmp_path / "migration.sqlite"
    completed = subprocess.run(
        [sys.executable, "-m", "app.init_db"],
        cwd=Path(__file__).resolve().parents[1],
        env=_initializer_environment(database_path, tmp_path / "storage"),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr

    engine = create_engine(f"sqlite:///{database_path.as_posix()}")
    try:
        names = set(inspect(engine).get_table_names())
        assert {"users", "docking_jobs", "vaccine_projects", "rdplmi_records", "compound_records", "stripe_webhook_events", "alembic_version"} <= names
        with engine.connect() as connection:
            migration_context = MigrationContext.configure(connection)
            assert compare_metadata(migration_context, Base.metadata) == []
    finally:
        engine.dispose()


def test_campaign_item_migration_preserves_existing_rows_and_matches_model(tmp_path: Path) -> None:
    database_path = tmp_path / "campaign-migration.sqlite"
    backend_dir = Path(__file__).resolve().parents[1]
    env = _initializer_environment(database_path, tmp_path / "campaign-storage")
    initialized = subprocess.run(
        [sys.executable, "-m", "app.init_db"], cwd=backend_dir,
        env=env, capture_output=True, text=True, timeout=60, check=False,
    )
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr

    engine = create_engine(f"sqlite:///{database_path.as_posix()}")
    try:
        with engine.connect() as connection:
            revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            assert revision == "f3a91d67c2b4"
            assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
            assert connection.execute(text("PRAGMA integrity_check")).scalar_one() == "ok"
            foreign_key_errors = connection.execute(text("PRAGMA foreign_key_check")).all()
            assert foreign_key_errors == []
    finally:
        engine.dispose()


@pytest.mark.parametrize("source_revision", ["c2d5a9f1e701", "d7e4a91c603b"])
def test_campaign_item_migration_upgrades_supported_revisions(tmp_path: Path, source_revision: str) -> None:
    database_path = tmp_path / f"campaign-from-{source_revision}.sqlite"
    backend_dir = Path(__file__).resolve().parents[1]
    env = _initializer_environment(database_path, tmp_path / f"storage-{source_revision}")
    initialized = subprocess.run(
        [sys.executable, "-m", "app.init_db"], cwd=backend_dir,
        env=env, capture_output=True, text=True, timeout=60, check=False,
    )
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr

    def run_alembic(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-m", "alembic", "-c", str(backend_dir / "alembic.ini"), *args],
            cwd=backend_dir, env=env, capture_output=True, text=True, timeout=60, check=False,
        )

    downgraded = run_alembic("downgrade", source_revision)
    assert downgraded.returncode == 0, downgraded.stdout + downgraded.stderr
    upgraded = run_alembic("upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr

    engine = create_engine(f"sqlite:///{database_path.as_posix()}")
    try:
        with engine.connect() as connection:
            assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "f3a91d67c2b4"
            assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
            assert connection.execute(text("PRAGMA integrity_check")).scalar_one() == "ok"
    finally:
        engine.dispose()


def test_campaign_item_downgrade_refuses_loss_then_empty_schema_roundtrips(tmp_path: Path) -> None:
    database_path = tmp_path / "campaign-downgrade.sqlite"
    backend_dir = Path(__file__).resolve().parents[1]
    env = _initializer_environment(database_path, tmp_path / "campaign-downgrade-storage")
    initialized = subprocess.run(
        [sys.executable, "-m", "app.init_db"], cwd=backend_dir,
        env=env, capture_output=True, text=True, timeout=60, check=False,
    )
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr

    with sqlite3.connect(database_path) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute(
            "INSERT INTO screening_campaign_items "
            "(id, campaign_id, compound_id, job_id, status, attempt, error_message, result_json, "
            "created_at, updated_at, structure_name, structure_input, structure_format, structure_validation_status) "
            "VALUES ('test-item', 'test-campaign', NULL, NULL, 'queued', 0, '', '{}', "
            "'2026-12-03 00:00:00', '2026-12-03 00:00:00', 'direct candidate', 'CCO', 'smiles', 'unverified')"
        )

    def run_alembic(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-m", "alembic", "-c", str(backend_dir / "alembic.ini"), *args],
            cwd=backend_dir, env=env, capture_output=True, text=True, timeout=60, check=False,
        )

    refused = run_alembic("downgrade", "d7e4a91c603b")
    assert refused.returncode != 0
    assert "Cannot downgrade screening campaign item schema" in refused.stderr
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "e8a42c7d91b0"
        assert connection.execute("SELECT structure_input FROM screening_campaign_items WHERE id='test-item'").fetchone()[0] == "CCO"
        connection.execute("DELETE FROM screening_campaign_items WHERE id='test-item'")

    downgraded = run_alembic("downgrade", "d7e4a91c603b")
    assert downgraded.returncode == 0, downgraded.stdout + downgraded.stderr
    upgraded = run_alembic("upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr

    engine = create_engine(f"sqlite:///{database_path.as_posix()}")
    try:
        with engine.connect() as connection:
            assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "f3a91d67c2b4"
            assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
            assert connection.execute(text("PRAGMA integrity_check")).scalar_one() == "ok"
            assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
    finally:
        engine.dispose()


def test_doi_identifier_migration_refuses_truncating_downgrade_and_round_trips(tmp_path: Path) -> None:
    database_path = tmp_path / "doi-migration.sqlite"
    completed = subprocess.run(
        [sys.executable, "-m", "app.init_db"], cwd=Path(__file__).resolve().parents[1],
        env=_initializer_environment(database_path, tmp_path / "doi-storage"),
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr

    engine = create_engine(f"sqlite:///{database_path.as_posix()}")
    backend_dir = Path(__file__).resolve().parents[1]
    alembic_env = _initializer_environment(database_path, tmp_path / "doi-storage")

    def run_alembic(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-m", "alembic", "-c", str(backend_dir / "alembic.ini"), *args],
            cwd=backend_dir, env=alembic_env, capture_output=True, text=True, timeout=60, check=False,
        )

    try:
        user = User(email="doi-migration@example.org", password_hash="test")
        from sqlalchemy.orm import Session

        with Session(engine) as db:
            db.add(user)
            db.flush()
            session = ResearchSession(user_id=user.id, title="DOI migration")
            db.add(session)
            db.flush()
            db.add(ResearchEvidence(
                session_id=session.id, user_id=user.id, source="Crossref",
                source_identifier="10.1234/" + "x" * 180, title="Long DOI",
                url="https://doi.org/example", snippet="", metadata_json={},
            ))
            db.add(ResearchReport(
                session_id=session.id, user_id=user.id, report_key="report-key",
                revision=1, title="Preserve this report", content_markdown="Report body.",
            ))
            db.add(ResearchHypothesis(
                session_id=session.id, user_id=user.id, title="Preserve this hypothesis",
                statement="A hypothesis statement.", rationale="", evidence_ids=[],
                review_status="unreviewed",
            ))
            db.add(ResearchExperimentPlan(
                session_id=session.id, user_id=user.id, title="Preserve this plan",
                objective="A reviewed experimental follow-up.", steps_json=["Define controls"],
                evidence_ids=[], status="proposed",
            ))
            db.add(ResearchMessage(
                session_id=session.id, user_id=user.id, role="assistant", content="Preserve this response feedback.",
                feedback_rating="helpful", feedback_comment="Retain until explicit removal.",
            ))
            db.add(ResearchAIRequest(
                session_id=session.id, user_id=user.id, provider="offline", model="",
                prompt_version="research-v1", status="succeeded", error_code="",
            ))
            db.commit()

        blocked_feedback_downgrade = run_alembic("downgrade", "27d9c6fae1b0")
        assert blocked_feedback_downgrade.returncode != 0
        assert "response feedback exists" in blocked_feedback_downgrade.stderr
        with engine.begin() as connection:
            connection.execute(text(
                "UPDATE research_messages SET feedback_rating = NULL, feedback_comment = NULL, "
                "feedback_updated_at = NULL"
            ))

        blocked_plan_downgrade = run_alembic("downgrade", "d3a71e9b4c20")
        assert blocked_plan_downgrade.returncode != 0
        assert "saved experiment plans exist" in blocked_plan_downgrade.stderr
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM research_experiment_plans"))

        blocked_audit_downgrade = run_alembic("downgrade", "a6382d41f0bc")
        assert blocked_audit_downgrade.returncode != 0
        assert "AI request audit records exist" in blocked_audit_downgrade.stderr
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM research_ai_requests"))

        blocked_report_downgrade = run_alembic("downgrade", "f42b8c01d6a9")
        assert blocked_report_downgrade.returncode != 0
        assert "saved report revisions exist" in blocked_report_downgrade.stderr

        with engine.begin() as connection:
            connection.execute(text("DELETE FROM research_reports"))
        blocked_hypothesis_downgrade = run_alembic("downgrade", "f42b8c01d6a9")
        assert blocked_hypothesis_downgrade.returncode != 0
        assert "saved research hypotheses exist" in blocked_hypothesis_downgrade.stderr
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM research_hypotheses"))
        downgraded = run_alembic("downgrade", "f42b8c01d6a9")
        assert downgraded.returncode == 0, downgraded.stdout + downgraded.stderr
        blocked_identifier_downgrade = run_alembic("downgrade", "e8319cb521a7")
        assert blocked_identifier_downgrade.returncode != 0
        assert "longer than 160" in blocked_identifier_downgrade.stderr
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM research_evidence"))
        downgraded = run_alembic("downgrade", "e8319cb521a7")
        assert downgraded.returncode == 0, downgraded.stdout + downgraded.stderr
        upgraded = run_alembic("upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
        with engine.connect() as connection:
            assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
    finally:
        engine.dispose()


def test_ai_cost_migration_refuses_to_discard_saved_estimates(tmp_path: Path) -> None:
    database_path = tmp_path / "ai-cost-migration.sqlite"
    backend_dir = Path(__file__).resolve().parents[1]
    env = _initializer_environment(database_path, tmp_path / "ai-cost-storage")
    initialized = subprocess.run(
        [sys.executable, "-m", "app.init_db"], cwd=backend_dir,
        env=env, capture_output=True, text=True, timeout=60, check=False,
    )
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    engine = create_engine(f"sqlite:///{database_path.as_posix()}")
    try:
        from sqlalchemy.orm import Session

        with Session(engine) as db:
            user = User(email="ai-cost-migration@example.org", password_hash="test")
            db.add(user)
            db.flush()
            session = ResearchSession(user_id=user.id, title="AI cost migration")
            db.add(session)
            db.flush()
            request = ResearchAIRequest(
                session_id=session.id, user_id=user.id, provider="openai_compatible", model="test",
                prompt_version="research-v1", status="succeeded", error_code="",
                input_tokens=1000, output_tokens=2000,
                input_rate_usd_per_million=Decimal("2.5"),
                output_rate_usd_per_million=Decimal("10"), estimated_cost_usd=Decimal("0.0225"),
            )
            db.add(request)
            db.commit()
            request_id = request.id

        downgraded = subprocess.run(
            [sys.executable, "-m", "alembic", "-c", str(backend_dir / "alembic.ini"), "downgrade", "51c8b041df72"],
            cwd=backend_dir, env=env, capture_output=True, text=True, timeout=60, check=False,
        )
        assert downgraded.returncode != 0
        assert "AI request cost estimates exist" in downgraded.stderr
        with engine.connect() as connection:
            saved = connection.execute(text(
                "SELECT estimated_cost_usd FROM research_ai_requests WHERE id = :request_id"
            ), {"request_id": request_id}).scalar_one()
            assert Decimal(str(saved)) == Decimal("0.02250000")
    finally:
        engine.dispose()


def test_initializer_refuses_existing_sqlite_database(tmp_path: Path) -> None:
    database_path = tmp_path / "existing.sqlite"
    existing_engine = create_engine(f"sqlite:///{database_path.as_posix()}")
    with existing_engine.begin() as connection:
        connection.execute(text("CREATE TABLE keep_me (value TEXT NOT NULL)"))
        connection.execute(text("INSERT INTO keep_me (value) VALUES ('preserved')"))
    existing_engine.dispose()

    completed = subprocess.run(
        [sys.executable, "-m", "app.init_db"],
        cwd=Path(__file__).resolve().parents[1],
        env=_initializer_environment(database_path, tmp_path / "storage"),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode != 0
    assert "non-empty database" in completed.stderr

    verification_engine = create_engine(f"sqlite:///{database_path.as_posix()}")
    try:
        assert inspect(verification_engine).get_table_names() == ["keep_me"]
        with verification_engine.connect() as connection:
            assert connection.execute(text("SELECT value FROM keep_me")).scalar_one() == "preserved"
    finally:
        verification_engine.dispose()
