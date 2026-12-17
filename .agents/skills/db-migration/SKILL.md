---
name: db-migration
description: Use for any database schema change in core/db/models.py or postgres_security.sql.
---
1. Follow expand-and-contract migrations so zero-downtime rollback remains safe.
2. Update `core/db/models.py` ensuring `tenant_id` is on every table and admin tables live in the `admin` schema on Postgres.
3. Generate an Alembic revision with `alembic revision --autogenerate -m "..."` and inspect both `upgrade()` and `downgrade()`.
4. Update `core/db/postgres_security.sql` if a new table needs `customer_api` grant denial or RLS policies.
