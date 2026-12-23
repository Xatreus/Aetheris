"""Recoverable app evaluation jobs. All user data lives in the encrypted payload."""

import sqlalchemy as sa
from alembic import op

revision = "004"
down_revision = "003"

jobs = sa.Table(
    "app_evaluations",
    sa.MetaData(),
    sa.Column("id", sa.String(32), primary_key=True),
    sa.Column("owner", sa.String(64), nullable=False, index=True),
    sa.Column("slot", sa.Integer, nullable=False),
    sa.Column("revision", sa.Integer, nullable=False),
    sa.Column("due", sa.BigInteger, index=True),
    sa.Column("phase", sa.String(20), nullable=False),
    sa.Column("updated", sa.BigInteger, nullable=False),
    sa.Column("payload", sa.LargeBinary, nullable=False),
    sa.UniqueConstraint("owner", "slot"),
    sa.CheckConstraint("slot >= 0 AND slot < 10"),
)


reports = sa.Table(
    "app_reports",
    jobs.metadata,
    sa.Column(
        "app",
        sa.String(32),
        sa.ForeignKey("app_evaluations.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("number", sa.Integer, primary_key=True),
    sa.Column("owner", sa.String(64), nullable=False),
    sa.Column("payload", sa.LargeBinary, nullable=False),
)


def upgrade():
    jobs.create(op.get_bind())
    reports.create(op.get_bind())


def downgrade():
    raise RuntimeError("Restore the prior backup to preserve evaluation history.")
