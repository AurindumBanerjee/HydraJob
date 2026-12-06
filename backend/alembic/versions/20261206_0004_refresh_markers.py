"""Remember when the last refresh ran so new jobs can be told apart.

Revision ID: 20261206_0004
Revises: 20261206_0003
Create Date: 2026-12-06 16:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261206_0004"
down_revision: str | Sequence[str] | None = "20261206_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the refresh timestamps to the profile."""
    op.add_column(
        "user_profiles", sa.Column("last_refresh_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "user_profiles",
        sa.Column("previous_refresh_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    """Drop the refresh timestamps."""
    op.drop_column("user_profiles", "previous_refresh_at")
    op.drop_column("user_profiles", "last_refresh_at")
