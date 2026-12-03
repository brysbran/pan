"""Reimport the catalog with HTTP and playlist stream sources."""

import sqlalchemy as sa
from alembic import op

revision = "0004_stream_proxy"
down_revision = "0003_catalog_sync"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(sa.text("UPDATE catalog_sync SET last_full_sync_at = NULL"))


def downgrade():
    pass
