"""Add direct CCTV event crop object key.

Revision ID: 0019_cctv_crop_key
Revises: 0018_fine_grained_taxonomy
"""

from alembic import op
import sqlalchemy as sa

revision = "0019_cctv_crop_key"
down_revision = "0018_fine_grained_taxonomy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("cctv_detection_events") as batch_op:
        batch_op.add_column(sa.Column("crop_object_key", sa.String(length=512), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("cctv_detection_events") as batch_op:
        batch_op.drop_column("crop_object_key")
