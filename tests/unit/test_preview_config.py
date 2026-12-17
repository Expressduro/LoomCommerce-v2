import pytest

from core.config import preview_settings


def test_preview_config(tmp_path):
    path = tmp_path / ".env.preview"
    assert preview_settings(path) == {}
    db = "NEON_HOST=example.neon.tech\nNEON_BRANCH=br-test\n"
    path.write_text(db)
    assert preview_settings(path)["NEON_BRANCH"] == "br-test"
    auth = (
        "AUTH0_ISSUER=https://example.us.auth0.com/\nAUTH0_CLIENT_ID=exampleclient\nADMIN_EMAIL_SHA256="
        + "a" * 64
    )
    path.write_text(db + auth)
    assert preview_settings(path)["AUTH0_CLIENT_ID"] == "exampleclient"
    for invalid in (
        db.replace("br-test", "../bad"),
        db + "AUTH0_CLIENT_ID=exampleclient",
        db + auth.replace("auth0.com/", "auth0.com.example/"),
        db + auth.replace("exampleclient", "../secret"),
    ):
        path.write_text(invalid)
        with pytest.raises(ValueError):
            preview_settings(path)
