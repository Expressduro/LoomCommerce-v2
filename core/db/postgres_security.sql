-- After alembic upgrade head, on a dedicated pilot database.
-- Provision a LOGIN role named loom_runtime via your secret manager first.
-- It must not own the tables, schemas or database. Never grant it migration privileges.
BEGIN;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA admin FROM PUBLIC;
GRANT USAGE ON SCHEMA public, admin TO loom_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.users, public.browser_grants,
public.products, public.conversations, public.turns, public.tool_calls,
public.handoff_tickets TO loom_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON admin.gap_clusters, admin.gap_events,
admin.resolutions, admin.knowledge_entries, admin.behavior_rules, admin.examples,
admin.prompt_versions, admin.eval_cases, admin.eval_runs TO loom_runtime;
GRANT SELECT, INSERT ON admin.audit_log TO loom_runtime;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public, admin TO loom_runtime;
COMMIT;
