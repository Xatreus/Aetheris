"""Preserve the unmanaged table outside tenant-visible storage."""

from alembic import op

from sightline.schema_v1 import metadata

revision = "001"
down_revision = None


def upgrade():
    metadata.create_all(op.get_bind(), checkfirst=False)


def downgrade():
    raise RuntimeError("Use the documented restore procedure to preserve evidence.")
