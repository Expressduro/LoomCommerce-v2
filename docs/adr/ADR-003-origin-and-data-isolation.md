# ADR-003: Separate Customer and Admin Origins, Schemas, and Roles

- **Context**: Customer views must never expose internal queues, unverified claims, or other customers' conversations (Problem Statement Constraint 1 & OWASP LLM02).
- **Decision**: Deploy `apps/web` (`localhost:3000`) and `apps/admin` (`localhost:3001`) as completely separate Next.js apps, separate `/api/v1/*` and `/api/admin/v1/*` API prefixes, separate PostgreSQL `admin` schema with `customer_api` role grant denials + Row-Level Security.
- **Consequences**: Zero code paths exist from the customer frontend to admin endpoints, verified by automated security tests returning HTTP 403 for customer tokens on every admin route.
