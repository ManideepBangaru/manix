"""Boot-only runtime configuration.

Everything that *can* live in Postgres now does (see ``harness.app_config`` and
``harness.model_registry``). This module holds only the handful of values that
physically cannot come from the DB because they are needed to reach the DB or
are consumed by the LangGraph runtime at boot (ADR-0010):

  - ``database_url``     — how to reach Postgres in the first place
  - ``langsmith_*``      — the LangGraph runtime reads these at boot

There is no ``.env`` file anymore. In docker these are set by the setup.sh-
generated ``docker-compose.override.yml`` + base compose; for native
``langgraph dev`` export them in your shell.
"""

from __future__ import annotations

import os
from functools import lru_cache

from pydantic import BaseModel

# Solo-mode owner. Kept here (not in the DB) because the very first DB reads
# need an owner id before app_config has loaded. Overridable via env for the
# rare non-default install; app_config.owner_id is authoritative at runtime.
DEFAULT_OWNER_ID = "me"


class Settings(BaseModel):
    database_url: str
    langsmith_tracing: bool
    langsmith_project: str


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    owner = os.environ.get("HARNESS_OWNER_ID", DEFAULT_OWNER_ID)
    # Default supervisor LangSmith project is ``harness-{owner}-supervisor``;
    # subagent invocations override per-call to ``harness-{owner}-{agent}``.
    # An explicit ``LANGSMITH_PROJECT`` env var takes precedence.
    default_project = f"harness-{owner}-supervisor"
    project = os.environ.get("LANGSMITH_PROJECT") or default_project

    # Propagate to env so the LangSmith SDK auto-tracer picks it up for any
    # untagged outer run (e.g. supervisor runs invoked through LangGraph
    # Server). ``setdefault`` so a user-set value isn't clobbered.
    os.environ.setdefault("LANGSMITH_PROJECT", project)

    # DATABASE_URI is the LangGraph production runtime's canonical env name
    # (uses the postgres:// scheme). DATABASE_URL is the legacy name we use
    # for our control-plane SQLAlchemy engine (postgresql://). Accept both;
    # normalise to the SQLAlchemy form (postgresql://) for downstream use.
    db = (
        os.environ.get("DATABASE_URL")
        or os.environ.get("DATABASE_URI")
        or "postgresql://harness:harness@localhost:5432/harness"
    )
    if db.startswith("postgres://"):
        db = "postgresql://" + db[len("postgres://"):]
    # Strip ?sslmode=... if the URI carries it — asyncpg / psycopg accept it
    # but our SQLAlchemy URL builder is happier without query params for the
    # local insecure case. Production deploys should re-add it explicitly.
    if "?" in db:
        db = db.split("?", 1)[0]

    return Settings(
        database_url=db,
        langsmith_tracing=os.environ.get("LANGSMITH_TRACING", "true").lower() == "true",
        langsmith_project=project,
    )
