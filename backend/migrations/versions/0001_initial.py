"""Create the initial Pan schema or adopt tables from the previous startup script."""

from pathlib import Path

from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    schema = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    for statement in schema.strip().rstrip(";").split(";"):
        op.execute(statement.strip())


def downgrade():
    op.drop_table("listening")
    op.drop_table("favorite")
    op.drop_table("account_session")
    op.drop_table("account")
    op.drop_table("station")
