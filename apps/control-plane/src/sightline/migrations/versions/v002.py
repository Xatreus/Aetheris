"""Expiring investigation history, separate from immutable evidence."""

import sqlalchemy as sa
from alembic import op

revision = "002"
down_revision = "001"

contexts = sa.Table(
    "investigation_contexts",
    sa.MetaData(),
    sa.Column("id", sa.String(32), primary_key=True),
    sa.Column("owner", sa.String(64), nullable=False, index=True),
    sa.Column("revision", sa.Integer, nullable=False),
    sa.Column("expires", sa.BigInteger, nullable=False, index=True),
    sa.Column("snapshot", sa.JSON, nullable=False),
)


def upgrade():
    contexts.create(op.get_bind())


def downgrade():
    raise RuntimeError("Restore the prior backup to preserve evidence.")
