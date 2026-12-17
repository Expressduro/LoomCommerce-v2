import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.docker_local import NAMES, create


def test_docker_credentials_are_unique_and_never_overwritten(tmp_path):
    path = tmp_path / ".env.docker"
    create(path)
    values = dict(line.split("=", 1) for line in path.read_text().splitlines())
    assert set(values) == set(NAMES)
    assert len(set(values.values())) == len(NAMES)
    with pytest.raises(FileExistsError):
        create(path)


def test_git_local_boundaries():
    root = Path(__file__).resolve().parents[2]
    if not shutil.which("git") or not (root / ".git").exists():
        pytest.skip("Git checkout required")
    private = [
        ".env",
        ".env.production",
        ".env.preview",
        ".env.docker",
        "apps/web/.env.local",
        "data/jwt.key",
        "customer.db",
        "auth.dpapi",
        "capture.har",
        "secrets/test.json",
    ]
    public = [".env.example", ".env.preview.example"]
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "--", *private, *public],
        cwd=root,
        text=True,
        capture_output=True,
        check=True,
    )
    assert set(result.stdout.splitlines()) == set(private)
    assert not subprocess.check_output(["git", "ls-files", "--", *private], cwd=root)
