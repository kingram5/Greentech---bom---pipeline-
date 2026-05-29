from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


def normalize(value: str) -> str:
    return "".join(ch.lower() for ch in str(value) if ch.isalnum())


def tokens(value: str) -> set[str]:
    return {chunk for chunk in __import__("re").findall(r"[a-z0-9]+", str(value).lower()) if chunk}


def fuzzy_matches(left: str, right: str) -> bool:
    left_tokens = tokens(left)
    right_tokens = tokens(right)
    if not left_tokens or not right_tokens:
        return False
    return left_tokens == right_tokens or left_tokens.issubset(right_tokens) or right_tokens.issubset(left_tokens)


@dataclass(slots=True)
class MatrixRow:
    source_label: str
    primary_sku: str
    aliases: list[str]
    category: str
    preferred_alternates: list[str] = field(default_factory=list)
    blocked: bool = False
    discontinued: bool = False
    notes: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MatrixRow":
        return cls(
            source_label=str(data.get("source_label", "")).strip(),
            primary_sku=str(data.get("primary_sku", "")).strip(),
            aliases=[str(x).strip() for x in data.get("aliases", []) if str(x).strip()],
            category=str(data.get("category", "")).strip(),
            preferred_alternates=[str(x).strip() for x in data.get("preferred_alternates", []) if str(x).strip()],
            blocked=bool(data.get("blocked", False)),
            discontinued=bool(data.get("discontinued", False)),
            notes=str(data.get("notes", "")).strip(),
        )


@dataclass(slots=True)
class CustomerMatrix:
    customer: str
    customer_id: str
    version: str
    category_defaults: dict[str, dict[str, Any]]
    blocked_skus: list[str]
    lines: list[MatrixRow]
    bundle_rules: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CustomerMatrix":
        return cls(
            customer=str(data.get("customer", "")).strip(),
            customer_id=str(data.get("customer_id", "")).strip(),
            version=str(data.get("version", "")).strip(),
            category_defaults={k: dict(v) for k, v in data.get("category_defaults", {}).items()},
            blocked_skus=[str(x).strip() for x in data.get("blocked_skus", []) if str(x).strip()],
            lines=[MatrixRow.from_dict(row) for row in data.get("lines", [])],
            bundle_rules=list(data.get("bundle_rules", [])),
        )

    def row_by_exact_sku(self, sku: str) -> MatrixRow | None:
        sku_norm = normalize(sku)
        for row in self.lines:
            if normalize(row.primary_sku) == sku_norm:
                return row
        return None

    def row_by_alias(self, text: str) -> MatrixRow | None:
        for row in self.lines:
            if any(fuzzy_matches(alias, text) for alias in row.aliases):
                return row
        return None

    def row_by_source_label(self, text: str) -> MatrixRow | None:
        text_norm = normalize(text)
        for row in self.lines:
            if normalize(row.source_label) == text_norm:
                return row
        return None

    def category_default(self, category: str) -> dict[str, Any] | None:
        return self.category_defaults.get(category)
