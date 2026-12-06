"""Add experience, salary floor and remote preference to the profile.

Revision ID: 20261206_0003
Revises: 20261114_0002
Create Date: 2026-12-06 12:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261206_0003"
down_revision: str | Sequence[str] | None = "20261114_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the new profile columns."""
    op.add_column("user_profiles", sa.Column("experience_years", sa.Float(), nullable=True))
    op.add_column("user_profiles", sa.Column("min_salary_lpa", sa.Float(), nullable=True))
    op.add_column(
        "user_profiles",
        sa.Column(
            "remote_in_india_ok",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Drop the new profile columns."""
    op.drop_column("user_profiles", "remote_in_india_ok")
    op.drop_column("user_profiles", "min_salary_lpa")
    op.drop_column("user_profiles", "experience_years")
