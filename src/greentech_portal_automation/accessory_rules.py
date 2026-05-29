"""Accessory derivation rules.

Plansets reliably specify the high-level architecture (panels, inverters,
storage) but routinely omit common accessories that the installer needs to
build the system: Q-cables, cell modems, CTs, terminators, monitoring kits,
label kits, conduit fittings, etc.

This module emits those missing-by-design line items DETERMINISTICALLY based
on inverter family + panel count + storage configuration. The rules live in
JSON files under `data/accessory-rules/<family>.json` so Kyle can edit
quantities and add SKUs without a code change.

Rules schema (per JSON file):
{
  "applies_when": {"inverter_family": "enphase"},
  "accessories": [
    {
      "category": "q_cable",
      "description": "Enphase Q-cable per microinverter",
      "qty_formula": "panel_count",
      "always_include": true
    },
    ...
  ]
}

qty_formula values understood:
  "panel_count"               - 1 per panel
  "inverter_count"            - 1 per inverter
  "storage_count"             - 1 per battery unit
  "ceil(panel_count / 3)"     - 1 per ~3 panels (Tesla MCI)
  "1"                         - fixed quantity
  positive integer string     - fixed quantity (e.g. "2")

`always_include: true` adds the accessory even if the planset BOM lists nothing
in that category. `always_include: false` only adds it when the planset BOM is
SILENT on this category (no line item present).
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class DerivedAccessory:
    category: str
    description: str
    qty: int
    source: str = "rule"  # marker so the renderer can show provenance


_RULES_ROOT = Path(__file__).resolve().parent.parent.parent / "data" / "accessory-rules"


def _evaluate_formula(formula: str, context: dict[str, int]) -> int:
    """Evaluate a tiny set of allowed formula expressions safely.

    Supports:
      - "panel_count", "inverter_count", "storage_count" (variables)
      - "ceil(<expr> / <int>)"
      - "<expr> + <expr>"
      - fixed integers
    """
    s = formula.strip()
    # Fixed integer.
    if s.isdigit():
        return int(s)
    # Variable lookup.
    if s in context:
        return max(0, int(context[s]))
    # ceil( <var> / N )
    m = re.match(r"ceil\(\s*(\w+)\s*/\s*(\d+)\s*\)\s*$", s)
    if m:
        var, denom = m.group(1), int(m.group(2))
        if var in context and denom > 0:
            return math.ceil(context[var] / denom)
    # <var> + <int>
    m = re.match(r"(\w+)\s*\+\s*(\d+)\s*$", s)
    if m:
        var, add = m.group(1), int(m.group(2))
        if var in context:
            return max(0, int(context[var]) + add)
    return 0


def _load_rules(family: str) -> dict[str, Any] | None:
    """Load the JSON rules file for a given inverter family. Returns None if
    the file doesn't exist (no rules defined yet → no accessories derived)."""
    path = _RULES_ROOT / f"{family}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def derive_accessories(
    inverter_family: str,
    panel_count: int,
    inverter_count: int = 0,
    storage_count: int = 0,
    bom_categories_present: set[str] | None = None,
) -> list[DerivedAccessory]:
    """Apply the rules for `inverter_family` and return the list of accessory
    line items that should be added to the BOM.

    `bom_categories_present` is the set of categories the planset BOM already
    lists. Rules with `always_include: false` are skipped when their category
    is already present (avoids double-counting).
    """
    rules_doc = _load_rules(inverter_family.lower().strip())
    if not rules_doc:
        return []
    bom_categories_present = bom_categories_present or set()
    accessories_cfg = rules_doc.get("accessories") or []
    inverter_count = inverter_count or panel_count  # microinverter default
    context = {
        "panel_count": panel_count,
        "inverter_count": inverter_count,
        "storage_count": storage_count,
    }
    out: list[DerivedAccessory] = []
    for acc in accessories_cfg:
        category = str(acc.get("category", "")).strip()
        if not category:
            continue
        always = bool(acc.get("always_include", False))
        if not always and category in bom_categories_present:
            continue
        qty = _evaluate_formula(str(acc.get("qty_formula", "0")), context)
        if qty <= 0:
            continue
        out.append(DerivedAccessory(
            category=category,
            description=str(acc.get("description", "")).strip() or category,
            qty=qty,
            source="rule",
        ))
    return out
