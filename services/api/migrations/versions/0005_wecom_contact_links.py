"""Add organization-scoped encrypted WeCom contact links."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_wecom_contact_links"
down_revision: Union[str, None] = "0004_wecom_callback_events"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "wecom_contact_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("external_user_id_hash", sa.String(length=64), nullable=False),
        sa.Column("external_user_id_ciphertext", sa.Text(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("linked_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["linked_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "external_user_id_hash", name="uq_wecom_contact_org_external_hash"),
    )
    op.create_index("ix_wecom_contact_links_org_customer", "wecom_contact_links", ["organization_id", "customer_id"])


def downgrade() -> None:
    op.drop_index("ix_wecom_contact_links_org_customer", table_name="wecom_contact_links")
    op.drop_table("wecom_contact_links")
