"""M4: matches, judge_cache, feedback, job_status.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-26
"""

import sqlalchemy as sa

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    ts = sa.DateTime(timezone=True)

    # A ForeignKey object can belong to one column only, so each column gets a new one.
    def resume_fk() -> sa.ForeignKey:
        return sa.ForeignKey("resumes.id", ondelete="CASCADE")

    def job_fk() -> sa.ForeignKey:
        return sa.ForeignKey("jobs.id", ondelete="CASCADE")

    op.create_table(
        "matches",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("resume_id", sa.Integer, resume_fk(), nullable=False),
        sa.Column("job_id", sa.Integer, job_fk(), nullable=False),
        sa.Column("filter_result", sa.String(10), nullable=False),
        sa.Column("filter_reason", sa.Text),
        sa.Column("filter_penalty", sa.Float, nullable=False),
        sa.Column("retrieval_score", sa.Float),
        sa.Column("rerank_score", sa.Float),
        sa.Column("llm_result", sa.JSON),
        sa.Column("taste_score", sa.Float),
        sa.Column("final_score", sa.Float),
        sa.Column("label", sa.String(20)),
        sa.Column("is_stretch", sa.Boolean, nullable=False),
        sa.Column("is_ai_pick", sa.Boolean, nullable=False),
        sa.Column("is_explore", sa.Boolean, nullable=False),
        sa.Column("explore_role", sa.String(255)),
        sa.Column("created_at", ts, nullable=False),
        sa.Column("updated_at", ts, nullable=False),
        sa.UniqueConstraint("resume_id", "job_id", name="uq_matches_resume_job"),
    )
    op.create_index("ix_matches_resume_final", "matches", ["resume_id", "final_score"])

    op.create_table(
        "judge_cache",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("resume_id", sa.Integer, resume_fk(), nullable=False),
        sa.Column("dedupe_hash", sa.String(40), nullable=False),
        sa.Column("result", sa.JSON, nullable=False),
        sa.Column("created_at", ts, nullable=False),
        sa.UniqueConstraint("resume_id", "dedupe_hash", name="uq_judge_cache_key"),
    )

    op.create_table(
        "feedback",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("job_id", sa.Integer, job_fk(), nullable=False, unique=True),
        sa.Column("thumb", sa.String(4), nullable=False),
        sa.Column("reason", sa.String(30)),
        sa.Column("created_at", ts, nullable=False),
    )

    op.create_table(
        "job_status",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("job_id", sa.Integer, job_fk(), nullable=False, unique=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("notes", sa.Text),
        sa.Column("updated_at", ts, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("job_status")
    op.drop_table("feedback")
    op.drop_table("judge_cache")
    op.drop_index("ix_matches_resume_final", table_name="matches")
    op.drop_table("matches")
