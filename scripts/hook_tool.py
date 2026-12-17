"""Run a local check with or without an activated virtual environment."""

import os
import subprocess
import sys
from pathlib import Path

if __name__ == "__main__":
    tool, *args = sys.argv[1:]
    if tool not in {"gitleaks", "ruff"}:
        raise SystemExit("Unknown check")
    folder = Path(__file__).resolve().parents[1] / ".venv"
    local = folder / ("Scripts/" + tool + ".exe" if os.name == "nt" else "bin/" + tool)
    raise SystemExit(subprocess.call([str(local) if local.is_file() else tool, *args]))
