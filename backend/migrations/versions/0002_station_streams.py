"""Store playback alternatives and directory availability."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002_station_streams"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("station", sa.Column("stream_sources", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")))
    op.add_column("station", sa.Column("catalog_available", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade():
    op.drop_column("station", "catalog_available")
    op.drop_column("station", "stream_sources")
