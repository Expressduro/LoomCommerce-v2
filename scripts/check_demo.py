"""Start both portals. Default to isolated SQLite, with explicit Neon development mode."""

import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

root = Path(__file__).resolve().parents[1]


def main():
    env = os.environ.copy()
    sys.path.insert(0, str(root))
    use_voice = (
        "--serve" in sys.argv and "--retailer" in sys.argv and "--local-only" not in sys.argv
    )
    if use_voice:
        from core.config import Settings

        configured = Settings()
    env["SPEECH_GROQ_KEY"] = ""
    env["SHOPPING_OPENROUTER_KEY"] = ""
    env["SHOPPING_GEMINI_KEY"] = ""
    env["SHOPPING_ADVICE_KEY"] = ""
    preview = "--preview" in sys.argv
    web, admin, api = (3460, 3461, 8460) if preview else (3000, 3001, 8000)
    webroot = root / "data" / "isolated-demo-3460" if preview else root
    for key in ("GROQ GEMINI OPENROUTER DEEPGRAM CARTESIA FIRECRAWL LIVEKIT").split():
        env[key + "_API_KEY"] = ""
    env.update(
        APP_ENV="local",
        LOCAL_SPEECH_MODEL=str(root / "data" / "vosk-model-small-en-us-0.15"),
        ALLOW_TENANT_BOOTSTRAP="false",
        LLM_RECORD_CASSETTE="false",
        LLM_REPLAY_CASSETTE="false",
        SAMPLE_CATALOG="false" if "--retailer" in sys.argv else "true",
        RETAILER_TEST="1" if "--retailer" in sys.argv else "0",
        RUN_LIVE_E2E="1",
        LANGFUSE_PUBLIC_KEY="",
        LANGFUSE_SECRET_KEY="",
        EMBEDDING_BACKEND="deterministic",
        NEXT_TELEMETRY_DISABLED="1",
        JWT_SECRET=secrets.token_urlsafe(48),
        COOKIE_SECURE="false",
        ENABLE_FIRECRAWL_CATALOG="false",
        ENABLE_FIRECRAWL_ADMIN_RESEARCH="false",
        WEB_ORIGIN=f"http://localhost:{web}",
        ADMIN_ORIGIN=f"http://localhost:{admin}",
        OIDC_CLIENT_ID="",
        PREVIEW_GOOGLE_ADMIN_HASH="",
        OIDC_CLIENT_SECRET="",
        API_PUBLIC_URL=f"http://localhost:{api}",
        USE_POSTGRES_RLS="false",
    )
    with tempfile.TemporaryDirectory() as tmp:
        env.update(
            DATABASE_URL="sqlite+aiosqlite:///" + (Path(tmp) / "check.sqlite").as_posix(),
            DATA_DIR=tmp,
        )
        procs = []
        jobs = [(api, root, [])]
        for port, folder in [(web, "web"), (admin, "admin")]:
            jobs.append(
                (
                    port,
                    webroot / "apps" / folder,
                    [
                        shutil.which("node"),
                        "node_modules/next/dist/bin/next",
                        "start",
                        "-H",
                        "127.0.0.1",
                        "-p",
                        str(port),
                    ],
                )
            )
        for port, _, _ in jobs:
            with socket.socket() as sock:
                try:
                    sock.bind(("127.0.0.1", port))
                except OSError as exc:
                    print(
                        f"Cannot start the isolated demo on port {port} ({exc}). Stop the previous preview or wait for the test run to finish.",
                        file=sys.stderr,
                    )
                    return 1
        os.environ.update(env)
        if "--neon" in sys.argv:
            from core.config import get_settings
            from scripts.neon_local import runtime_url

            settings = get_settings()
            settings.database_url = runtime_url()
            settings.use_postgres_rls = True
            settings.oidc_tenant = "demo-store"
            if preview and "--serve" in sys.argv:
                from scripts.auth0_local import ADMIN_HASH, CLIENT, ISSUER, crypt, path

                if CLIENT and not path().is_file():
                    raise RuntimeError("Install the configured Auth0 credential first")
                if CLIENT:
                    settings.oidc_client_id = CLIENT
                    settings.oidc_issuer = ISSUER
                    settings.oidc_client_secret = crypt(path().read_bytes()).decode()
                    settings.oidc_accounts = {}
                    settings.preview_google_admin_hash = ADMIN_HASH
                    if not settings.oidc_ready:
                        raise RuntimeError("Auth0 setup incomplete")
                    print(
                        "Auth0 enabled. Staff password sign-in requires enrollment and MFA.",
                        flush=True,
                    )
            print("Persistent Neon development preview (loopback only)", flush=True)
        if use_voice:
            # Only the API receives voice and advice keys. Keep test and browser environments isolated.
            from core.config import get_settings

            settings = get_settings()
            settings.groq_api_key = configured.groq_api_key.strip()
            settings.gemini_api_key = configured.gemini_api_key.strip()
            settings.openrouter_api_key = configured.openrouter_api_key.strip()
            settings.embedding_backend = "auto"
            settings.deepgram_api_key = configured.deepgram_api_key.strip()
            settings.speech_groq_key = configured.groq_api_key.strip()
            settings.shopping_gemini_key = configured.gemini_api_key.strip()
            settings.gemini_model = configured.gemini_model
            settings.shopping_openrouter_key = configured.openrouter_api_key.strip()
            settings.openrouter_model = configured.openrouter_model
            settings.shopping_advice_key = configured.groq_api_key.strip()
            settings.firecrawl_api_key = configured.firecrawl_api_key.strip()
            settings.enable_firecrawl_catalog = configured.enable_firecrawl_catalog
            os.environ["LOOM_MARKET_SEARCH"] = "1"
            settings.cartesia_api_key = configured.cartesia_api_key.strip()
            print(
                "Recordings may use Deepgram and Groq. Buying advice and intent use Gemini, OpenRouter free models and Groq when configured. Use --local-only to disable.",
                flush=True,
            )
        if preview and "--serve" in sys.argv:
            from core.shop_trace import configure

            configure(root / "data" / "logs")
        import uvicorn

        server = uvicorn.Server(
            uvicorn.Config(
                "apps.api.main:app",
                host="127.0.0.1",
                port=api,
                log_level="warning",
                ws_max_size=6100000,
                access_log=False,
                timeout_graceful_shutdown=6,
            )
        )
        thread = threading.Thread(target=server.run)
        thread.start()
        try:
            for _port, cwd, args in jobs[1:]:
                procs.append(
                    subprocess.Popen(
                        args,
                        cwd=cwd,
                        env=env,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                )
            for port, _, _ in jobs:
                for _ in range(80):
                    if any(p.poll() is not None for p in procs):
                        raise RuntimeError("A demo service exited")
                    try:
                        with urllib.request.urlopen(
                            f"http://127.0.0.1:{port}/" + ("health" if port == api else ""),
                            timeout=2,
                        ):
                            break
                    except OSError:
                        time.sleep(0.5)
                else:
                    raise RuntimeError(f"Port {port} failed readiness")
            if "--serve" in sys.argv:
                print(
                    f"Shopper  http://localhost:{web}   Staff  http://localhost:{admin}", flush=True
                )
                input("Press Enter to end this preview. ")
                return 0
            return subprocess.call(
                [sys.executable, "-m", "pytest", "tests/e2e", "-q", "--tb=short"], env=env, cwd=root
            )
        finally:
            server.should_exit = True
            # Windows locks the temporary SQLite file until lifespan teardown.
            thread.join()
            for p in procs:
                if p.poll() is None:
                    p.terminate()
                p.wait(timeout=10)


if __name__ == "__main__":
    # Give the extra review journey its own disposable database and request quota.
    if (
        {"--preview", "--local-only"} <= set(sys.argv)
        and "--serve" not in sys.argv
        and "PYTEST_ADDOPTS" not in os.environ
    ):
        for selection in ("not test_review_window_in_browser", "test_review_window_in_browser"):
            result = subprocess.call(
                [sys.executable, *sys.argv],
                env={**os.environ, "PYTEST_ADDOPTS": f"-k '{selection}'"},
            )
            if result:
                sys.exit(result)
        sys.exit(0)
    sys.exit(main())
