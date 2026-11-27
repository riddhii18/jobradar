"""M3: companies, jobs (with full-text search column), agent_runs.stats.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-26
"""

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    ts = sa.DateTime(timezone=True)

    op.create_table(
        "companies",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("ats", sa.String(30), nullable=False),
        sa.Column("ats_token", sa.String(255), nullable=False),
        sa.Column("careers_url", sa.String(500)),
        sa.Column("tier", sa.Integer, nullable=False),
        sa.Column("discovered_via", sa.String(50), nullable=False),
        sa.Column("watch", sa.Boolean, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("last_polled_at", ts),
        sa.Column("last_job_seen_at", ts),
        sa.Column("consecutive_failures", sa.Integer, nullable=False),
        sa.Column("created_at", ts, nullable=False),
        sa.UniqueConstraint("ats", "ats_token", name="uq_companies_ats_token"),
    )

    op.create_table(
        "jobs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("source", sa.String(30), nullable=False),
        sa.Column("external_id", sa.String(255), nullable=False),
        sa.Column("dedupe_hash", sa.String(40), nullable=False),
        sa.Column("duplicate_of_id", sa.Integer, sa.ForeignKey("jobs.id", ondelete="SET NULL")),
        sa.Column("company_id", sa.Integer, sa.ForeignKey("companies.id", ondelete="SET NULL")),
        sa.Column("company_name", sa.String(255), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("location", sa.String(500)),
        sa.Column("remote", sa.Boolean),
        sa.Column("employment_type", sa.String(50)),
        sa.Column("salary_min", sa.Integer),
        sa.Column("salary_max", sa.Integer),
        sa.Column("salary_currency", sa.String(10)),
        sa.Column("description", sa.Text, nullable=False),
        sa.Column("apply_url", sa.String(1000)),
        sa.Column("ats_type", sa.String(30)),
        sa.Column("posted_at", ts),
        sa.Column("first_seen_at", ts, nullable=False),
        sa.Column("last_seen_at", ts, nullable=False),
        sa.Column("active", sa.Boolean, nullable=False),
        sa.Column("missed_polls", sa.Integer, nullable=False),
        sa.Column("embedding", Vector(384)),
        # Postgres keeps this up to date itself. Title words weigh more (A) than body (B).
        sa.Column(
            "search_vector",
            sa.dialects.postgresql.TSVECTOR,
            sa.Computed(
                "setweight(to_tsvector('english', coalesce(title, '')), 'A') || "
                "setweight(to_tsvector('english', coalesce(company_name, '')), 'A') || "
                "setweight(to_tsvector('english', coalesce(description, '')), 'B')",
                persisted=True,
            ),
        ),
        sa.UniqueConstraint("source", "external_id", name="uq_jobs_source_external_id"),
    )
    op.create_index("ix_jobs_dedupe_hash", "jobs", ["dedupe_hash"])
    op.create_index("ix_jobs_company_id", "jobs", ["company_id"])
    op.create_index("ix_jobs_search_vector", "jobs", ["search_vector"], postgresql_using="gin")

    op.add_column("agent_runs", sa.Column("stats", sa.JSON))


def downgrade() -> None:
    op.drop_column("agent_runs", "stats")
    op.drop_table("jobs")
    op.drop_table("companies")
