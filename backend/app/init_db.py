"""Explicit initializer for a brand-new local development database.

Existing databases must be upgraded through a reviewed Alembic migration.
This command intentionally refuses to infer or stamp an existing schema.
"""

from pathlib import Path
from sqlalchemy import inspect
from sqlalchemy.engine import Engine
from alembic import command
from alembic.config import Config

from app.config import get_settings
from app.database import Base, engine
import app.models  # noqa: F401  Register all mapped tables.


def create_new_test_schema(target_engine: Engine, environment: str) -> list[str]:
    if environment.lower() in {"production", "prod"}:
        raise RuntimeError("Refusing create_all in production; use an approved Alembic procedure.")

    existing_tables = inspect(target_engine).get_table_names()
    if existing_tables:
        names = ", ".join(sorted(existing_tables))
        raise RuntimeError(
            "Refusing to initialize a non-empty database "
            f"({names}). Existing databases require a reviewed Alembic migration."
        )

    Base.metadata.create_all(bind=target_engine)
    return sorted(Base.metadata.tables)


def main() -> None:
    settings = get_settings()
    if settings.environment.lower() in {"production", "prod"}:
        raise RuntimeError("Refusing database initialization in production.")
    existing_tables = inspect(engine).get_table_names()
    if existing_tables:
        names = ", ".join(sorted(existing_tables))
        raise RuntimeError(
            "Refusing to initialize a non-empty database "
            f"({names}). Existing databases require a reviewed Alembic procedure."
        )
    alembic_config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(alembic_config, "head")
    print("Initialized a new development database at the Alembic head revision.")


if __name__ == "__main__":
    main()
