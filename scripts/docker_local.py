"""Generate private credentials once for a new local Compose stack."""

import os
import secrets
from pathlib import Path

NAMES = (
    "POSTGRES_PASSWORD",
    "LANGFUSE_DB_PASSWORD",
    "LANGFUSE_NEXTAUTH_SECRET",
    "LANGFUSE_SALT",
    "GRAFANA_ADMIN_PASSWORD",
    "LIVEKIT_API_KEY",
    "LIVEKIT_API_SECRET",
)


def create(path: Path) -> None:
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        for name in NAMES:
            out.write(f"{name}=local_{secrets.token_hex(32)}\n")


if __name__ == "__main__":
    try:
        create(Path(__file__).resolve().parents[1] / ".env.docker")
    except FileExistsError:
        raise SystemExit("Existing .env.docker left unchanged.") from None
