import os
import sys
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool, text
from sqlalchemy.engine import make_url

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from backend.db_sqlalchemy import get_database_url, load_root_env, mask_database_url
from backend.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Always load root .env and validate DATABASE_URL (refuses silent SQLite fallback on broken MySQL config)
load_root_env()
resolved_db_url = get_database_url()
parsed_db_url = make_url(resolved_db_url)
masked_db_url = mask_database_url(resolved_db_url)

print(f"[alembic] Active dialect: {parsed_db_url.get_backend_name()} | URL: {masked_db_url}", file=sys.stderr)

config.set_main_option("sqlalchemy.url", resolved_db_url.replace("%", "%%"))
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    try:
        with connectable.connect() as connection:
            # Verify live connectivity before applying migrations (close autobegin txn cleanly)
            connection.execute(text("SELECT 1"))
            connection.commit()
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
                render_as_batch=connection.dialect.name == "sqlite",
            )
            with context.begin_transaction():
                context.run_migrations()
            connection.commit()
    except Exception as exc:
        raise RuntimeError(
            f"Alembic failed to connect to {parsed_db_url.get_backend_name()} ({masked_db_url}): {exc}\n"
            "No migrations were applied and Alembic will NOT fall back to SQLite."
        ) from exc
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
