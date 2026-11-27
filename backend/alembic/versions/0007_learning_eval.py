"""M9: learned ranking weights and matching evals.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-26
"""

import sqlalchemy as sa

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The three retrieval parts, kept per match so the learner and the eval can use them.
    for column in ("keyword_score", "semantic_score", "skill_score"):
        op.add_column("matches", sa.Column(column, sa.Float))

    # What the job's scores were when I rated it (before the rating changed my taste).
    op.add_column("feedback", sa.Column("signals", sa.JSON))

    op.add_column(
        "settings",
        sa.Column("use_learned_weights", sa.Boolean, nullable=False, server_default=sa.false()),
    )

    op.create_table(
        "ranking_models",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("n_ratings", sa.Integer, nullable=False),
        sa.Column("n_train", sa.Integer, nullable=False),
        sa.Column("n_val", sa.Integer, nullable=False),
        sa.Column("features", sa.JSON, nullable=False),
        sa.Column("coefficients", sa.JSON, nullable=False),
        sa.Column("intercept", sa.Float, nullable=False),
        sa.Column("means", sa.JSON, nullable=False),
        sa.Column("stds", sa.JSON, nullable=False),
        sa.Column("metrics", sa.JSON, nullable=False),
        sa.Column("hand_weights", sa.JSON, nullable=False),
        sa.Column("learned_weights", sa.JSON),
        sa.Column("accepted", sa.Boolean, nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("trained_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_ranking_models_user_trained", "ranking_models", ["user_id", "trained_at"])

    op.create_table(
        "eval_runs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("resume_id", sa.Integer, sa.ForeignKey("resumes.id", ondelete="SET NULL")),
        sa.Column("source", sa.String(100), nullable=False),
        sa.Column("n_labels", sa.Integer, nullable=False),
        sa.Column("n_relevant", sa.Integer, nullable=False),
        sa.Column("k", sa.Integer, nullable=False),
        sa.Column("metrics", sa.JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("eval_runs")
    op.drop_index("ix_ranking_models_user_trained", table_name="ranking_models")
    op.drop_table("ranking_models")
    op.drop_column("settings", "use_learned_weights")
    op.drop_column("feedback", "signals")
    for column in ("skill_score", "semantic_score", "keyword_score"):
        op.drop_column("matches", column)
