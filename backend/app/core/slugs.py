"""Slug rules shared by models and services (no imports from either)."""

from __future__ import annotations

import re
import unicodedata


def developer_slug(name: str | None) -> str | None:
    """URL key of a developer profile, derived from the developer name every listing shows.

    Unicode-aware so an Arabic company name keeps its letters instead of collapsing to "".
    The same function builds the link on the property page, resolves the profile, and links a
    listing to its saved developer, so they can never disagree."""
    if not name:
        return None
    norm = unicodedata.normalize("NFKC", name).casefold()
    slug = re.sub(r"[^\w]+", "-", norm, flags=re.UNICODE).replace("_", "-").strip("-")
    return slug[:80] or None
