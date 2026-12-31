"""Create source-tracked product knowledge entries."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0007_product_knowledge"
down_revision: Union[str, None] = "0006_wecom_contact_profiles"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "product_knowledge_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("brand", sa.String(length=80), nullable=False, server_default="尊界"),
        sa.Column("model_name", sa.String(length=120), nullable=False),
        sa.Column("version_name", sa.String(length=160), nullable=True),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("fact_key", sa.String(length=120), nullable=False),
        sa.Column("fact_value", sa.Text(), nullable=False),
        sa.Column("source_url", sa.String(length=1000), nullable=False),
        sa.Column("source_title", sa.String(length=240), nullable=False),
        sa.Column("source_type", sa.String(length=24), nullable=False, server_default="official"),
        sa.Column("verification_status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column("verified_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["verified_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "model_name", "version_name", "fact_key", "source_url", name="uq_product_knowledge_org_fact_source"),
    )
    op.create_index("ix_product_knowledge_org_model_status", "product_knowledge_entries", ["organization_id", "model_name", "verification_status"])
    op.create_index("ix_product_knowledge_org_category", "product_knowledge_entries", ["organization_id", "category"])


def downgrade() -> None:
    op.drop_index("ix_product_knowledge_org_category", table_name="product_knowledge_entries")
    op.drop_index("ix_product_knowledge_org_model_status", table_name="product_knowledge_entries")
    op.drop_table("product_knowledge_entries")
