"""
Browser (end-to-end) tests with Playwright for Python.

    pip install -r requirements-dev.txt
    python -m playwright install chromium     # once (and: install firefox)
    pytest e2e                                # starts the app on a fresh seeded SQLite DB

Set E2E_BROWSER=firefox to run them in Firefox.

The app server is started once per test session by `scripts/e2e_server.py`
on port 8766 (override with E2E_PORT). It is a separate folder from `tests/`
so the normal `pytest` run stays fast and browser-free.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

playwright_api = pytest.importorskip("playwright.sync_api", reason="install playwright to run browser tests")

BACKEND = Path(__file__).resolve().parents[1]
PORT = int(os.environ.get("E2E_PORT", "8766"))
BASE_URL = f"http://127.0.0.1:{PORT}"
BROWSER = os.environ.get("E2E_BROWSER", "chromium")  # chromium | firefox
PASSWORD = "Demo@12345!"
USERS = {"admin": "admin@example.com", "hr": "hr@example.com", "manager": "manager@example.com", "employee": "employee@example.com"}
PATIENCE = 20000  # ms to wait for something to appear; the server also processes payroll and trains models meanwhile
playwright_api.expect.set_options(timeout=PATIENCE)


@pytest.fixture(scope="session")
def server():
    env = {**os.environ, "E2E_API_PORT": str(PORT)}
    proc = subprocess.Popen([sys.executable, "-m", "scripts.e2e_server"], cwd=BACKEND, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        for _ in range(240):  # seeding two years of history and training the models takes a while
            try:
                urllib.request.urlopen(f"{BASE_URL}/health/ready", timeout=1)
                break
            except OSError:
                if proc.poll() is not None:
                    raise RuntimeError("e2e server exited early") from None
                time.sleep(1)
        else:
            raise RuntimeError("e2e server did not start")
        # Warm up: the first fetch of each static file is slow on Windows, which made the first test time out.
        frontend = os.path.join(os.path.dirname(BACKEND), "frontend")
        for root, _, files in os.walk(frontend):
            for f in files:
                if f.endswith((".js", ".css", ".html", ".svg")):
                    rel = os.path.relpath(os.path.join(root, f), frontend).replace(os.sep, "/")
                    try:
                        urllib.request.urlopen(f"{BASE_URL}/{rel}", timeout=10).read()
                    except OSError:
                        pass
        yield BASE_URL
    finally:
        proc.terminate()
        proc.wait(timeout=15)


@pytest.fixture(scope="session")
def browser():
    with playwright_api.sync_playwright() as p:
        b = getattr(p, BROWSER).launch()
        yield b
        b.close()


@pytest.fixture
def page(browser, server):
    """A fresh browser context per test; fails the test on JS errors or CSP violations."""
    context = browser.new_context(base_url=server, viewport={"width": 1366, "height": 900})
    pg = context.new_page()
    pg.set_default_timeout(PATIENCE)
    pg.set_default_navigation_timeout(30000)  # first load after a cold start can be slow on Windows
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(f"JS error: {e}"))
    pg.on("console", lambda m: m.type in ("error", "warning") and re.search("Content.Security.Policy", m.text) and errors.append(m.text))
    yield pg
    context.close()
    assert not errors, errors


@pytest.fixture
def mobile_page(browser, server):
    touch = {"has_touch": True} if BROWSER == "firefox" else {"has_touch": True, "is_mobile": True}  # Firefox can't emulate a phone
    context = browser.new_context(base_url=server, viewport={"width": 390, "height": 844}, **touch)
    pg = context.new_page()
    pg.set_default_timeout(PATIENCE)
    pg.set_default_navigation_timeout(30000)  # first load after a cold start can be slow on Windows
    yield pg
    context.close()


def login(page, role: str) -> None:
    page.goto("/#/login")
    page.get_by_label("Email").fill(USERS[role])
    page.get_by_label("Password", exact=True).fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    playwright_api.expect(page.get_by_role("heading", level=1)).to_contain_text("Good")


def logout(page) -> None:
    page.get_by_role("button", name="Account menu").click()
    page.get_by_role("menuitem", name="Sign out").click()
    playwright_api.expect(page).to_have_url(f"{BASE_URL}/#/login")


def css_rgb(value: str) -> tuple[int, int, int]:
    """Red, green and blue (0-255) of a computed CSS colour, ignoring its alpha.

    See-through panels use color-mix(), which the browser reports as "color(srgb 0.05 0.09 0.15 / 0.62)"
    instead of "rgb(14, 22, 38)".
    """
    m = re.match(r"color\(srgb\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)", value)
    if m:
        return tuple(round(float(x) * 255) for x in m.groups())  # type: ignore[return-value]
    m = re.match(r"rgba?\(\s*(\d+),\s*(\d+),\s*(\d+)", value)
    assert m, f"not a colour I can read: {value}"
    return tuple(int(x) for x in m.groups())  # type: ignore[return-value]
