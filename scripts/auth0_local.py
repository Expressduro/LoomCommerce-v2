"""Install the confidential client credential for this Windows account only."""

from core.config import preview_settings
from scripts.neon_local import credential, crypt

_local = preview_settings()
CLIENT = _local.get("AUTH0_CLIENT_ID", "")
ISSUER = _local.get("AUTH0_ISSUER", "")
ADMIN_HASH = _local.get("ADMIN_EMAIL_SHA256", "")


def path():
    if not CLIENT:
        raise RuntimeError("Configure Auth0 in .env.preview first")
    return credential().with_name(CLIENT + ".dpapi")


if __name__ == "__main__":
    import re
    import tkinter as tk

    path().parent.mkdir(exist_ok=True, parents=True)
    window = tk.Tk()
    window.title("LoomCommerce - Auth0 local setup")
    window.geometry("460x145")
    tk.Label(window, text="LoomCommerce Local - Auth0 client secret").pack(pady=8)
    field = tk.Entry(window, show="*", width=54)
    field.pack()
    field.focus_set()
    status = tk.Label(window, text="Windows encrypted storage for this account")
    status.pack()

    def save(event=None):
        data = field.get().strip().encode()
        if not re.fullmatch(rb"[a-zA-Z0-9_-]{32,128}", data):
            status.config(text="Invalid credential format")
            return
        locked = crypt(data, True)
        if crypt(locked) != data or path().exists():
            status.config(text="Check existing credential")
            return
        with path().open("xb") as out:
            out.write(locked)
        field.delete(0, tk.END)
        window.clipboard_clear()
        window.destroy()

    tk.Button(window, text="Save encrypted", command=save).pack()
    window.bind("<Return>", save)
    window.mainloop()
