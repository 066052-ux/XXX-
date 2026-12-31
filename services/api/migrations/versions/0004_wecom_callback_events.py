"""Add encrypted WeCom callback event inbox."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_wecom_callback_events"
down_revision: Union[str, None] = "0003_org_timezone"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "wecom_callback_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("event_hash", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=80), nullable=False),
        sa.Column("change_type", sa.String(length=80), nullable=True),
        sa.Column("external_user_id_ciphertext", sa.Text(), nullable=True),
        sa.Column("user_id_ciphertext", sa.Text(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processing_status", sa.String(length=24), nullable=False, server_default="received"),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "event_hash", name="uq_wecom_event_org_hash"),
    )
    op.create_index(
        "ix_wecom_events_org_status_received",
        "wecom_callback_events",
        ["organization_id", "processing_status", "received_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_wecom_events_org_status_received", table_name="wecom_callback_events")
    op.drop_table("wecom_callback_events")
