"""M8: LinkedIn resolver columns, Easy-Apply helpers, push subscriptions, notifications,
career-page hashes.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-26
"""

import sqlalchemy as sa

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Job Resolver: a LinkedIn copy points at the company's own ATS posting.
    op.add_column("jobs", sa.Column("resolution", sa.String(20)))
    op.add_column(
        "jobs",
        sa.Column(
            "resolved_job_id",
            sa.Integer,
            sa.ForeignKey("jobs.id", ondelete="SET NULL", name="fk_jobs_resolved_job_id"),
        ),
    )
    op.add_column(
        "jobs", sa.Column("snippet_only", sa.Boolean, nullable=False, server_default=sa.false())
    )
    op.create_index("ix_jobs_resolution", "jobs", ["resolution"])

    # Career-Page Reader: hash of the cleaned page, so an unchanged page costs no LLM call.
    op.add_column("companies", sa.Column("page_hash", sa.String(64)))

    # Notifier: which matches were already announced.
    op.add_column("matches", sa.Column("notified_at", sa.DateTime(timezone=True)))

    # Settings: notification preferences (quiet hours...). JSON like the other rule columns.
    op.add_column(
        "settings",
        sa.Column("notifications", sa.JSON, nullable=False, server_default=sa.text("'{}'")),
    )

    op.create_table(
        "linkedin_helpers",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "resume_id", sa.Integer, sa.ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "job_id", sa.Integer, sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("result", sa.JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("resume_id", "job_id", name="uq_linkedin_helpers_key"),
    )

    op.create_table(
        "push_subscriptions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("endpoint", sa.String(1000), nullable=False, unique=True),
        sa.Column("p256dh", sa.String(255), nullable=False),
        sa.Column("auth", sa.String(255), nullable=False),
        sa.Column("user_agent", sa.String(500)),
        sa.Column("last_success_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("push_subscriptions")
    op.drop_table("linkedin_helpers")
    op.drop_column("settings", "notifications")
    op.drop_column("matches", "notified_at")
    op.drop_column("companies", "page_hash")
    op.drop_index("ix_jobs_resolution", table_name="jobs")
    op.drop_column("jobs", "snippet_only")
    op.drop_constraint("fk_jobs_resolved_job_id", "jobs", type_="foreignkey")
    op.drop_column("jobs", "resolved_job_id")
    op.drop_column("jobs", "resolution")
