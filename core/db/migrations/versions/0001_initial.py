"""Initial expand-and-contract baseline schema (all 14 roadmap tables + products + handoff_tickets)."""

from __future__ import annotations

from alembic import op

from core.db.models import Base

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
