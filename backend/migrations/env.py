from alembic import context
from sqlalchemy import text

from backend.db import engine
from backend.models import Base


if context.is_offline_mode():
    context.configure(dialect_name=engine.dialect.name, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    with engine.begin() as connection:
        # Serialize startup migrations before Alembic reads the current revision.
        connection.execute(text("SELECT pg_advisory_xact_lock(1885433393)"))
        context.configure(connection=connection, target_metadata=Base.metadata, compare_server_default=True)
        context.run_migrations()
