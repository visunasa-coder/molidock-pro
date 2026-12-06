from alembic import context
from sqlalchemy import create_engine, pool

from app.config import get_settings

config = context.config
settings = get_settings()


def refuse_production_migration() -> None:
    if settings.environment.lower() in {"production", "prod"}:
        raise RuntimeError(
            "Alembic migrations are blocked in production until the "
            "migration and baseline procedure has been explicitly reviewed."
        )


# Fail closed before importing app.database, which creates a SQLAlchemy engine.
refuse_production_migration()

from app.database import Base  # noqa: E402
import app.models  # noqa: E402  # Register models in Base.metadata.

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    refuse_production_migration()
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    refuse_production_migration()
    connectable = create_engine(
        settings.database_url,
        poolclass=pool.NullPool,
        future=True,
    )

    try:
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
            )

            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
