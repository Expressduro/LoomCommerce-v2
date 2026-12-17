"""Add revocable browser sessions and one-use OIDC grants."""

from alembic import op

from core.db.models import BrowserGrant

revision = "0002_browser"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    BrowserGrant.__table__.create(op.get_bind(), checkfirst=True)


def downgrade():
    BrowserGrant.__table__.drop(op.get_bind(), checkfirst=True)
