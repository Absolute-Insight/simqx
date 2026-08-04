"""Alembic environment.

Online mode only. Offline (`--sql`) generation is deliberately unsupported:
migrations run at startup against a live database under an advisory lock, and a
second, untested code path that emits SQL for a human to apply is a way for the
two to drift.
"""

from alembic import context
from sqlalchemy import engine_from_config, pool

from simqx.core.db import Base

# Importing the models registers them on Base.metadata, which is what
# autogenerate diffs against. New model modules must be imported here.
from simqx.platform import models_for_migrations  # noqa: F401

config = context.config
target_metadata = Base.metadata


def run_migrations_online() -> None:
    connectable = config.attributes.get('connection', None)

    if connectable is None:
        engine = engine_from_config(
            config.get_section(config.config_ini_section, {}),
            prefix='sqlalchemy.',
            poolclass=pool.NullPool,
        )
        with engine.connect() as connection:
            _run(connection)
        engine.dispose()
    else:
        _run(connectable)


def _run(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
        # Constraint names come from the metadata convention, so autogenerate
        # produces stable names rather than backend-invented ones.
        render_as_batch=False,
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise RuntimeError('Offline migration generation is not supported; run migrations against a live database.')

run_migrations_online()
