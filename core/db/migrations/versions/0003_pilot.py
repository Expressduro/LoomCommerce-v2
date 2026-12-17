"""Tenant boundaries for the combined application service. Run as migration owner."""

import sqlalchemy as sa
from alembic import op

revision = "0003_pilot"
down_revision = "0002_browser"
branch_labels = None
depends_on = None

shared = "users browser_grants products conversations turns tool_calls handoff_tickets".split()
staff = "gap_clusters gap_events resolutions knowledge_entries behavior_rules examples prompt_versions eval_cases eval_runs audit_log".split()


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("CREATE SCHEMA IF NOT EXISTS admin")
    op.execute("REVOKE ALL ON SCHEMA admin FROM PUBLIC")
    op.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    for table in staff:
        op.execute(f"ALTER TABLE public.{table} SET SCHEMA admin")
    for table in ("gap_clusters", "gap_events"):
        op.alter_column(table, "product_id", schema="admin", type_=sa.BigInteger())
    for schema, names in (("admin", staff), ("public", shared)):
        for table in names:
            name = f"{schema}.{table}"
            op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
            expr = "tenant_id = current_setting('app.tenant_id',true)"
            for mode in ("PERMISSIVE", "RESTRICTIVE"):
                op.execute(
                    f"CREATE POLICY loom_{mode.lower()} ON {name} AS {mode} USING ({expr}) WITH CHECK ({expr})"
                )
            op.execute(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        raise RuntimeError(
            "Restore the reviewed database snapshot to avoid silently removing tenant isolation."
        )
