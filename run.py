"""
Start HRMS with one command - from the VS Code terminal (or any terminal):

    python run.py                 # http://localhost:8000, opens your browser
    python run.py --port 8080     # use another port
    python run.py --no-browser    # don't open the browser
    python run.py --no-reload     # don't restart when the code changes
    python run.py --reset-data    # delete the local SQLite DB and re-seed demo data
    python run.py --employees 5000   # performance tests: add sample employees until there are 5,000
    python run.py --keep-sessions # stay signed in between starts (by default every start signs everyone out)

On the first run this script sets everything up automatically:
  1. creates the Python virtual environment  (backend/.venv)
  2. installs the requirements               (again only when requirements.txt changes)
  3. creates .env with freshly generated secret keys (if it doesn't exist)
  4. creates/updates the database tables     (alembic upgrade head; a copy of your data is kept first)
  5. adds demo users + 50 sample employees   (skipped if already there, never in production)
  6. signs everyone out, so the app opens at the sign-in page (not with --keep-sessions)
then starts the server and opens the app in your browser. Press Ctrl+C to stop.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
VENV = BACKEND / ".venv"
VENV_PY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
REQUIREMENTS = BACKEND / "requirements.txt"
STAMP = VENV / ".requirements.sha256"
ENV_FILE = ROOT / ".env"
ENV_EXAMPLE = ROOT / ".env.example"


def say(msg: str) -> None:
    print(f"[HRMS] {msg}", flush=True)


def run(cmd: list[str], **kw) -> None:
    result = subprocess.run(cmd, **kw)
    if result.returncode != 0:
        sys.exit(f"[HRMS] Command failed: {' '.join(map(str, cmd))}")


# ---------------------------------------------------------------------------
# Stage 1 - runs with whatever `python` you typed: prepare the venv
# ---------------------------------------------------------------------------
def ensure_venv() -> None:
    if sys.version_info < (3, 11):
        sys.exit("[HRMS] Python 3.11 or newer is required. Download it from https://www.python.org/downloads/")
    if not VENV_PY.exists():
        say("Creating virtual environment (first run only)...")
        run([sys.executable, "-m", "venv", str(VENV)])
    digest = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    if not STAMP.exists() or STAMP.read_text().strip() != digest:
        say("Installing requirements (first run takes a minute or two)...")
        run([str(VENV_PY), "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", str(REQUIREMENTS)])
        STAMP.write_text(digest)


def ensure_env_file() -> None:
    if ENV_FILE.exists():
        return
    say("Creating .env with new secret keys...")
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    jwt = secrets.token_urlsafe(48)
    fernet = base64.urlsafe_b64encode(os.urandom(32)).decode()  # a valid Fernet key
    lines = []
    for line in text.splitlines():
        if line.startswith("JWT_SECRET_KEY="):
            line = f"JWT_SECRET_KEY={jwt}"
        elif line.startswith("FIELD_ENCRYPTION_KEYS="):
            line = f"FIELD_ENCRYPTION_KEYS={fernet}"
        lines.append(line)
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    say("IMPORTANT: back up FIELD_ENCRYPTION_KEYS from .env - encrypted data can't be read without it.")


# ---------------------------------------------------------------------------
# Stage 2 - runs inside the venv: database + server + browser
# ---------------------------------------------------------------------------
def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def is_hrms(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/health", timeout=2) as r:
            return json.load(r).get("service") == "hrms"
    except (OSError, ValueError, AttributeError):
        return False


def open_browser_when_ready(url: str) -> None:
    def wait_and_open() -> None:
        for _ in range(60):
            try:
                urllib.request.urlopen(f"{url}/health/ready", timeout=1)
                say(f"Opening {url} in your browser...")
                webbrowser.open(url)
                return
            except OSError:
                time.sleep(0.5)
    threading.Thread(target=wait_and_open, daemon=True).start()


def reset_data(settings) -> None:
    if settings.is_production:
        sys.exit("[HRMS] --reset-data is not available in production.")
    if not settings.database_url.startswith("sqlite:///"):
        sys.exit("[HRMS] --reset-data only works with the local SQLite database.")
    db_file = Path(settings.database_url.removeprefix("sqlite:///"))
    try:  # the -wal and -shm files belong to the old database and would damage the new one
        for file in (db_file, db_file.with_name(db_file.name + "-wal"), db_file.with_name(db_file.name + "-shm")):
            if file.exists():
                file.unlink()
                say(f"Deleted {file.name}")
    except PermissionError:
        sys.exit(f"[HRMS] {db_file.name} is in use. Stop the running HRMS (Ctrl+C) and try again.")


def start(args: argparse.Namespace) -> None:
    os.chdir(BACKEND)
    sys.path.insert(0, str(BACKEND))
    url = f"http://localhost:{args.port}"

    if port_in_use(args.port):
        if is_hrms(f"http://127.0.0.1:{args.port}"):
            say(f"HRMS is already running at {url}")
            if not args.no_browser:
                webbrowser.open(url)
            return
        sys.exit(f"[HRMS] Port {args.port} is used by another program. Try:  python run.py --port 8080")

    from app.core.config import settings

    if args.reset_data:
        reset_data(settings)

    say("Updating database tables...")
    run([sys.executable, "-m", "scripts.backup", "--before-upgrade"])
    run([sys.executable, "-m", "alembic", "upgrade", "head"], stdout=subprocess.DEVNULL)
    if settings.is_production:
        run([sys.executable, "-m", "scripts.seed", "--reference"])
    else:
        say("Checking demo data...")
        run([sys.executable, "-m", "scripts.seed", *(["--employees", str(args.employees)] if args.employees else [])])
    if not args.keep_sessions:
        run([sys.executable, "-m", "scripts.sign_out_all"])

    import uvicorn

    print()
    say(f"App:       {url}")
    if not settings.is_production:
        say(f"API docs:  {url}/docs")
        say("Sign in:   admin@example.com / Demo@12345!   (also hr@, manager@, employee@example.com)")
    say("Press Ctrl+C to stop.\n")
    if not args.no_browser:
        open_browser_when_ready(url)
    uvicorn.run("app.main:app", host="127.0.0.1", port=args.port, reload=args.reload,
                reload_dirs=[str(BACKEND / "app")] if args.reload else None, log_level="info")


def main() -> None:
    parser = argparse.ArgumentParser(description="Start HRMS")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-browser", action="store_true", help="don't open the browser")
    parser.add_argument("--no-reload", dest="reload", action="store_false", help="don't restart on code changes")
    parser.add_argument("--reset-data", action="store_true", help="delete the local SQLite DB and re-seed")
    parser.add_argument("--employees", type=int, metavar="N", help="add sample employees until there are N (e.g. 5000)")
    parser.add_argument("--keep-sessions", action="store_true", help="stay signed in between starts (by default every start signs everyone out)")
    parser.add_argument("--inside-venv", action="store_true", help=argparse.SUPPRESS)
    args, _ = parser.parse_known_args()

    if not args.inside_venv:
        ensure_venv()
        ensure_env_file()
        # Re-run this script with the venv's Python, passing the same options.
        try:
            code = subprocess.call([str(VENV_PY), __file__, "--inside-venv", *sys.argv[1:]])
        except KeyboardInterrupt:
            code = 0
        sys.exit(code)

    try:
        start(args)
    except KeyboardInterrupt:
        say("Stopped.")


if __name__ == "__main__":
    main()
