"""Map installer/customer names (as they appear in email subjects) to the
customer_slug used to look up `data/customer-matrices/{slug}.json`.

Subject-line names can be inconsistent (case, abbreviations). Normalize before
lookup. Add entries as new installers come online.
"""
from __future__ import annotations


# slug → list of accepted display names (case-insensitive)
_ACCOUNTS: dict[str, list[str]] = {
    "dawn-to-dusk": ["dawn to dusk", "dawn-to-dusk", "dawn 2 dusk", "d2d"],
    "mayer-solar": ["mayer solar", "mayer"],
    "nxt-level": ["nxt level", "nxt-level"],
    "solar-scouts": ["solar scouts"],
    "ths-home-solar": ["ths", "ths home solar", "ths solar"],
    "trojan-solar": ["trojan solar", "trojan"],
    "gamma-strategies": ["gamma strategies", "gamma"],
    "solar-time": ["solar time"],
    "sandhu-solar": ["sandhu solar", "sandhu"],
}


def _norm(s: str) -> str:
    return " ".join(s.lower().split())


_NAME_TO_SLUG: dict[str, str] = {
    _norm(name): slug for slug, names in _ACCOUNTS.items() for name in names
}


def resolve_slug(display_name: str) -> str | None:
    """Look up the matrix slug for a customer/installer display name (case
    insensitive, whitespace-normalized). Returns None if not recognized."""
    return _NAME_TO_SLUG.get(_norm(display_name))
