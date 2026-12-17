# ADR-006: Six Numeric Release Gates & Dual-Mode Database Support

- **Context**: Without numeric CI and publish gates, evals degrade into telemetry; additionally, local development on Windows may lack Docker Desktop.
- **Decision**: Block lesson activation and CI merges unless all 6 gates pass (paraphrases >=90%, negative controls 100%, golden regressions 0, red-team failures 0, core prompt <=1,200 tokens, added p95 latency <50 ms). Support PostgreSQL 16 + `pgvector` in production/Docker and SQLite WAL async locally via SQLAlchemy 2.
- **Consequences**: Full production governance is enforced identically in CI, local dev, and Docker deployments.
