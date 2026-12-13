from __future__ import annotations

from backend.matchers.base import Matcher

MATCHER_NAMES = ["LoFTR"]
DEFAULT_MATCHER = "LoFTR"


def create_matcher(name: str = DEFAULT_MATCHER) -> Matcher:
    if name == "LoFTR":
        from backend.matchers.loftr import LoftrMatcher
        return LoftrMatcher()
    raise ValueError(f"Unknown matcher: {name}")
