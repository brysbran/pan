"""Track catalog synchronization state."""

import sqlalchemy as sa
from alembic import op

revision = "0003_catalog_sync"
down_revision = "0002_station_streams"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "catalog_sync",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("last_change_at", sa.DateTime(timezone=True)),
        sa.Column("last_full_sync_at", sa.DateTime(timezone=True)),
        sa.Column("last_sync_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("id = 1", name="catalog_sync_single_row"),
    )


def downgrade():
    op.drop_table("catalog_sync")
