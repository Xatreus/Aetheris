"""Private workspace credentials and explicitly saved experiments."""

import sqlalchemy as sa
from alembic import op

revision = "003"
down_revision = "002"

items = sa.Table(
    "workspace_items",
    sa.MetaData(),
    sa.Column("owner", sa.String(64), primary_key=True),
    sa.Column("kind", sa.String(16), primary_key=True),
    sa.Column("id", sa.String(32), primary_key=True),
    sa.Column("created", sa.BigInteger, nullable=False),
    sa.Column("ciphertext", sa.LargeBinary, nullable=False),
)


def upgrade():
    items.create(op.get_bind())


def downgrade():
    raise RuntimeError("Restore the prior backup to preserve workspace data.")
