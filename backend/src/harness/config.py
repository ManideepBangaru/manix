"""Runtime configuration loaded from environment."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel

load_dotenv()


class Settings(BaseModel):
    database_url: str
    owner_id: str
    skills_root: Path
    ollama_base_url: str
    langsmith_tracing: bool
    langsmith_project: str
    memory_server_url: str
    memory_server_bearer_token: str
    autoseed_agent_if_empty: bool


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    owner = os.environ.get("HARNESS_OWNER_ID", "me")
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
        owner_id=owner,
        skills_root=Path(
            os.environ.get(
                "HARNESS_SKILLS_ROOT",
                str(Path(__file__).resolve().parents[2] / "data" / "skills"),
            )
        ),
        ollama_base_url=os.environ.get("OLLAMA_BASE_URL", "http://host.docker.internal:11434"),
        langsmith_tracing=os.environ.get("LANGSMITH_TRACING", "true").lower() == "true",
        langsmith_project=project,
        # Memory server (ADR-0001). Default URL targets the docker-compose
        # service name; native dev outside compose should override to
        # ``http://localhost:8765/mcp``. Bearer token MUST match the
        # memory-server container's ``MEMORY_SERVER_BEARER_TOKEN`` — the
        # two apps share the env var name so a single ``.env`` value
        # configures both.
        memory_server_url=os.environ.get(
            "MEMORY_SERVER_URL", "http://memory-server:8765/mcp"
        ),
        memory_server_bearer_token=os.environ.get(
            "MEMORY_SERVER_BEARER_TOKEN", ""
        ),
        # On first boot, seed one general-purpose agent if the owner has none
        # (and a cloud provider key is set) so /chat works immediately. Set to
        # false once you've curated your own agents. See harness/seed.py.
        autoseed_agent_if_empty=os.environ.get(
            "HARNESS_AUTOSEED_AGENT_IF_EMPTY", "true"
        ).lower()
        in {"1", "true", "yes"},
    )
