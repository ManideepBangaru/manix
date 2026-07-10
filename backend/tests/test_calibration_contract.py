"""Regression contract for movie-taste recalibration wording.

These assertions avoid an external model call while protecting the precise
intent that must reach the Ask-User card.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROUTER_TEMPLATE = ROOT / "migrations" / "005_prompt_templates.sql"
MOVIE_SKILL = ROOT / "data" / "skills" / "me" / "5df5dda8-6c37-4326-80e6-f9ed8da83b7b" / "SKILL.md"


def test_refresh_taste_is_a_calibration_intent_in_router_template() -> None:
    content = ROUTER_TEMPLATE.read_text(encoding="utf-8").lower()
    assert "refresh" in content
    assert "calibration request—not a\nrecommendation request" in content
    assert "before giving any recommendations" in content


def test_movie_skill_calibrates_refresh_before_recommending() -> None:
    content = MOVIE_SKILL.read_text(encoding="utf-8").lower()
    assert '"refresh my taste"' in content
    assert "do not recommend anything in the same turn until calibration resolves" in content
