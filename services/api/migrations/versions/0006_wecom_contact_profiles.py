"""Store minimized WeCom customer contact profile fields."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006_wecom_contact_profiles"
down_revision: Union[str, None] = "0005_wecom_contact_links"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "wecom_contact_profiles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("external_user_id_hash", sa.String(length=64), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=True),
        sa.Column("position", sa.String(length=160), nullable=True),
        sa.Column("company_name", sa.String(length=160), nullable=True),
        sa.Column("company_full_name", sa.String(length=240), nullable=True),
        sa.Column("contact_type", sa.Integer(), nullable=True),
        sa.Column("add_way", sa.Integer(), nullable=True),
        sa.Column("state", sa.String(length=160), nullable=True),
        sa.Column("follow_users", sa.JSON(), nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "external_user_id_hash", name="uq_wecom_profile_org_external_hash"),
    )
    op.create_index(
        "ix_wecom_profiles_org_synced",
        "wecom_contact_profiles",
        ["organization_id", "synced_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_wecom_profiles_org_synced", table_name="wecom_contact_profiles")
    op.drop_table("wecom_contact_profiles")
