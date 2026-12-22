from logging.config import fileConfig

from alembic import context

from home_butler.core.config import get_settings
from home_butler.db import models  # noqa: F401  (registers tables on Base.metadata)
from home_butler.db.base import Base
from home_butler.db.session import make_engine

# --------------------------------------------------
# 1. SETTINGS
# --------------------------------------------------

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
database_url = get_settings().database_url


# --------------------------------------------------
# 2. RUN THE MIGRATIONS
# --------------------------------------------------


def run_offline():
    # Writes the SQL out instead of running it
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_online():
    engine = make_engine(database_url)
    with engine.connect() as connection:
        # Batch mode lets SQLite alter tables by copying them
        context.configure(
            connection=connection, target_metadata=target_metadata, render_as_batch=True
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_offline()
else:
    run_online()
