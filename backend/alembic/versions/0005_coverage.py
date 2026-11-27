"""M7: discovery_candidates (the board-discovery queue), companies (enabled, tier) index.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-26
"""

import sqlalchemy as sa

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "discovery_candidates",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("ats", sa.String(30), nullable=False),
        sa.Column("ats_token", sa.String(255), nullable=False),
        sa.Column("discovered_via", sa.String(50), nullable=False),
        sa.Column("source_url", sa.String(1000)),
        sa.Column("name_hint", sa.String(255)),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("error", sa.Text),
        sa.Column("checked_at", sa.DateTime(timezone=True)),
        sa.Column("company_id", sa.Integer, sa.ForeignKey("companies.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("ats", "ats_token", name="uq_discovery_ats_token"),
    )
    op.create_index("ix_discovery_status", "discovery_candidates", ["status", "id"])
    op.create_index("ix_companies_enabled_tier", "companies", ["enabled", "tier"])


def downgrade() -> None:
    op.drop_index("ix_companies_enabled_tier", table_name="companies")
    op.drop_index("ix_discovery_status", table_name="discovery_candidates")
    op.drop_table("discovery_candidates")
