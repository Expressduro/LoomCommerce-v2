"""Windows-only credential for the loopback Neon development preview."""

import ctypes as c
import os
from ctypes import wintypes
from pathlib import Path
from urllib.parse import quote

from core.config import preview_settings

_local = preview_settings()
HOST = _local.get("NEON_HOST", "")
BRANCH = _local.get("NEON_BRANCH", "")
ROLE = "loom_runtime"


class Blob(c.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", c.c_void_p)]


def crypt(data, encrypt=False):
    buf = c.create_string_buffer(data)
    src = Blob(len(data), c.addressof(buf))
    dest = Blob()
    fn = c.windll.crypt32.CryptProtectData if encrypt else c.windll.crypt32.CryptUnprotectData
    if not fn(c.byref(src), None, None, None, None, 1, c.byref(dest)):
        raise c.WinError()
    try:
        return c.string_at(dest.data, dest.size)
    finally:
        c.windll.kernel32.LocalFree(c.c_void_p(dest.data))


def credential():
    if not HOST or not BRANCH:
        raise RuntimeError("Configure .env.preview before using Neon")
    return Path(os.environ["LOCALAPPDATA"]) / "LoomCommerce" / (BRANCH + ".dpapi")


def runtime_url():
    password = crypt(credential().read_bytes()).decode()
    return f"postgresql+asyncpg://{ROLE}:{quote(password, safe='')}@{HOST}/neondb"


if __name__ == "__main__":
    import getpass
    import sys

    if sys.argv[1:] == ["--status"]:
        print("ready" if BRANCH and credential().is_file() else "temporary")
        raise SystemExit(0)
    if not sys.stdin.isatty() or sys.platform != "win32":
        raise SystemExit("Windows terminal required")
    path = credential()
    path.parent.mkdir(exist_ok=True, parents=True)
    if path.exists():
        raise SystemExit("Already configured")
    value = getpass.getpass("Development role password (hidden): ").encode()
    if len(value) < 10:
        raise SystemExit("Missing credential")
    locked = crypt(value, True)
    if crypt(locked) != value:
        raise SystemExit("Windows credential check failed")
    with path.open("xb") as stream:
        stream.write(locked)
    print("Development credential saved with Windows DPAPI.")
