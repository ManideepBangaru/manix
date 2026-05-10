"""First-run convenience: make sure *some* Postgres server is reachable.

Order of attempts (each step short-circuits on success):

1. Connect to ``DATABASE_URL`` directly.
2. If a Docker daemon is running, start (or create) a ``harness-pg`` container
   matching the URL's creds/port.
3. If no Docker, look for a local Postgres install (Homebrew on macOS,
   ``pg_ctl`` / systemd elsewhere) and start it. Then ensure the role+db.
4. Re-attempt the connection.

This is solo-mode-friendly DX. Production should always pass a real
``DATABASE_URL`` and skip the Docker / local-install branches via
``HARNESS_AUTOSTART_DB=false``.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import time
from urllib.parse import urlparse

import asyncpg

from harness.db import sync_database_url
from harness.logging_setup import get_logger

log = get_logger(__name__)

CONTAINER_NAME = "harness-pg"
POSTGRES_IMAGE = "postgres:16"
WAIT_TIMEOUT_S = 25.0


async def bootstrap_postgres() -> None:
    """Ensure a Postgres server matching DATABASE_URL is reachable."""
    if os.environ.get("HARNESS_AUTOSTART_DB", "true").lower() == "false":
        return

    url = sync_database_url()
    parsed = urlparse(url)

    if await _can_connect(url):
        return

    log.warning(
        "bootstrap.server_unreachable",
        host=parsed.hostname,
        port=parsed.port,
        message="will try docker, then local postgres",
    )

    if _docker_available():
        if _start_docker_postgres(parsed):
            if await _wait_for_connect(url):
                log.info("bootstrap.docker_ready", container=CONTAINER_NAME)
                return
    else:
        log.info("bootstrap.docker_unavailable")

    if _local_postgres_available():
        if _start_local_postgres():
            _ensure_local_role_and_db(parsed)
            if await _wait_for_connect(url):
                log.info("bootstrap.local_ready")
                return
    else:
        log.info("bootstrap.local_unavailable")

    raise RuntimeError(
        f"Could not reach Postgres at {parsed.hostname}:{parsed.port}. "
        "Start one (e.g. `docker run -d --name harness-pg -p 5432:5432 "
        "-e POSTGRES_USER=harness -e POSTGRES_PASSWORD=harness postgres:16`) "
        "and retry, or set HARNESS_AUTOSTART_DB=false to disable this check."
    )


# ---------------------------------------------------------------------------
# connection probing
# ---------------------------------------------------------------------------


async def _can_connect(url: str) -> bool:
    """True if we can open a connection (target DB existence does not matter)."""
    try:
        conn = await asyncpg.connect(url, timeout=2.0)
        await conn.close()
        return True
    except asyncpg.InvalidCatalogNameError:
        return True  # server is up; the missing DB will be created later
    except Exception:
        return False


async def _wait_for_connect(url: str, timeout: float = WAIT_TIMEOUT_S) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if await _can_connect(url):
            return True
        await asyncio.sleep(0.5)
    return False


# ---------------------------------------------------------------------------
# Docker branch
# ---------------------------------------------------------------------------


def _docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        subprocess.run(
            ["docker", "info"],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return True
    except Exception:
        return False


def _start_docker_postgres(parsed) -> bool:
    user = parsed.username or "harness"
    password = parsed.password or "harness"
    port = parsed.port or 5432

    existing = subprocess.run(
        ["docker", "ps", "-a", "--filter", f"name=^{CONTAINER_NAME}$", "--format", "{{.Status}}"],
        capture_output=True,
        text=True,
        timeout=5,
    ).stdout.strip()

    try:
        if existing.startswith("Up"):
            log.info("bootstrap.docker_already_running", container=CONTAINER_NAME)
            return True
        if existing:  # exists but stopped
            log.info("bootstrap.docker_starting_existing", container=CONTAINER_NAME)
            subprocess.run(["docker", "start", CONTAINER_NAME], check=True, timeout=10)
            return True
        log.info("bootstrap.docker_creating", container=CONTAINER_NAME, port=port)
        subprocess.run(
            [
                "docker", "run", "-d",
                "--name", CONTAINER_NAME,
                "-e", f"POSTGRES_USER={user}",
                "-e", f"POSTGRES_PASSWORD={password}",
                "-p", f"{port}:5432",
                POSTGRES_IMAGE,
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            timeout=30,
        )
        return True
    except subprocess.SubprocessError as e:
        log.error("bootstrap.docker_failed", error=str(e))
        return False


# ---------------------------------------------------------------------------
# Local-install branch
# ---------------------------------------------------------------------------


def _local_postgres_available() -> bool:
    return bool(shutil.which("pg_isready") or shutil.which("pg_ctl") or shutil.which("psql"))


def _start_local_postgres() -> bool:
    """Best-effort: start whatever the host's package manager set up."""
    if sys.platform == "darwin" and shutil.which("brew"):
        # Try the most common formulas in order.
        for formula in ("postgresql@16", "postgresql@15", "postgresql@14", "postgresql"):
            try:
                r = subprocess.run(
                    ["brew", "services", "start", formula],
                    capture_output=True, text=True, timeout=10,
                )
                if r.returncode == 0:
                    log.info("bootstrap.brew_started", formula=formula)
                    return True
            except subprocess.SubprocessError:
                continue
        return False

    if sys.platform.startswith("linux") and shutil.which("systemctl"):
        try:
            r = subprocess.run(
                ["sudo", "-n", "systemctl", "start", "postgresql"],
                capture_output=True, text=True, timeout=10,
            )
            if r.returncode == 0:
                log.info("bootstrap.systemd_started")
                return True
        except subprocess.SubprocessError:
            pass
        return False

    return False


def _ensure_local_role_and_db(parsed) -> None:
    """Create the role + database on a local Postgres if they don't exist.

    Local installs typically grant peer auth to the OS user as a superuser,
    which is what we exploit here. We connect as that user (no password)
    and create the harness role/db using ``psql``.
    """
    if not shutil.which("psql"):
        return

    user = parsed.username or "harness"
    password = parsed.password or "harness"
    db = (parsed.path or "").lstrip("/") or "harness"
    port = parsed.port or 5432

    base = ["psql", "-h", "localhost", "-p", str(port), "-d", "postgres", "-tAc"]
    statements = [
        f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{user}') "
        f"THEN CREATE ROLE \"{user}\" WITH LOGIN SUPERUSER PASSWORD '{password}'; END IF; END $$;",
        f"SELECT 1 FROM pg_database WHERE datname='{db}';",
    ]
    try:
        subprocess.run(base + [statements[0]], check=False, timeout=10)
        exists = subprocess.run(
            base + [statements[1]],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip()
        if exists != "1":
            subprocess.run(
                base + [f'CREATE DATABASE "{db}" OWNER "{user}";'],
                check=False, timeout=10,
            )
            log.info("bootstrap.local_db_created", db=db, owner=user)
    except subprocess.SubprocessError as e:
        log.warning("bootstrap.local_provisioning_failed", error=str(e))
