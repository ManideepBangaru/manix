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


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings(
        database_url=os.environ.get(
            "DATABASE_URL",
            "postgresql://harness:harness@localhost:5432/harness",
        ),
        owner_id=os.environ.get("HARNESS_OWNER_ID", "me"),
        skills_root=Path(
            os.environ.get(
                "HARNESS_SKILLS_ROOT",
                str(Path(__file__).resolve().parents[2] / "data" / "skills"),
            )
        ),
        ollama_base_url=os.environ.get("OLLAMA_BASE_URL", "http://host.docker.internal:11434"),
        langsmith_tracing=os.environ.get("LANGSMITH_TRACING", "true").lower() == "true",
        langsmith_project=os.environ.get("LANGSMITH_PROJECT", "harness-me"),
    )
