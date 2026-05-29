from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .bom import BomInput, expand_bom
from .bom_pdf_parser import BomLineItem, BomQuote, parse_bom_pdf
from .matrix import load_customer_matrix_by_slug
from .catalog import (
    Catalog,
    SECTION_ELECTRICAL,
    SECTION_INVERTER,
    SECTION_OTHER,
    SECTION_PANELS,
    SECTION_RACKING,
    SECTION_STORAGE,
    Categorization,
    categorize_bom_line,
)


PHASE_1_SECTIONS = (SECTION_PANELS, SECTION_INVERTER, SECTION_RACKING, SECTION_STORAGE)
PANELS_AND_RACKING_SECTIONS = (SECTION_PANELS, SECTION_RACKING)
RACKING_ONLY_SECTIONS = (SECTION_RACKING,)


@dataclass(slots=True)
class CategoryDiff:
    section: str
    category: str
    expected_qty: int  # from actual BOM
    expected_skus: list[str]
    computed_qty: int  # from expand_bom
    computed_skus: list[str]
    status: str  # "MATCH" | "QTY_MISMATCH" | "MISSING_FROM_MATH" | "EXTRA_IN_MATH"


@dataclass(slots=True)
class OrderReport:
    order_number: str
    quote_number: str
    customer: str
    job_name: str
    expand_bom_error: str | None
    diffs_by_section: dict[str, list[CategoryDiff]] = field(default_factory=dict)
    electrical_skus_skipped: list[str] = field(default_factory=list)
    unclassified_skus: list[str] = field(default_factory=list)

    @property
    def fully_matched(self) -> bool:
        if self.expand_bom_error:
            return False
        for diffs in self.diffs_by_section.values():
            if any(d.status != "MATCH" for d in diffs):
                return False
        return True


@dataclass(slots=True)
class HarnessReport:
    orders: list[OrderReport] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        passed = sum(1 for o in self.orders if o.fully_matched)
        failed = sum(1 for o in self.orders if not o.fully_matched)
        with_error = sum(1 for o in self.orders if o.expand_bom_error)
        spec_gaps: Counter[str] = Counter()
        category_gaps: Counter[tuple[str, str]] = Counter()
        for order in self.orders:
            if order.expand_bom_error:
                spec_gaps[order.expand_bom_error.splitlines()[0][:120]] += 1
            for section, diffs in order.diffs_by_section.items():
                for d in diffs:
                    if d.status != "MATCH":
                        category_gaps[(section, d.category, d.status)] += 1
        return {
            "total_orders": len(self.orders),
            "fully_matched": passed,
            "failed": failed,
            "expand_bom_errors": with_error,
            "spec_gap_top_reasons": spec_gaps.most_common(10),
            "category_gap_top_reasons": [
                {"section": s, "category": c, "status": st, "count": n}
                for (s, c, st), n in category_gaps.most_common(15)
            ],
        }


def _load_planset_inputs(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _bom_input_from_planset(planset: dict[str, Any]) -> BomInput:
    return BomInput.from_dict({
        "customer_slug": planset.get("customer_slug", ""),
        "panel_sku": planset.get("panel_sku", ""),
        "panel_wattage": planset.get("panel_wattage", 0),
        "row_groups": planset.get("row_groups", []),
        "inverter_system": planset.get("inverter_system", "enphase"),
        "racking_mfr": planset.get("racking_mfr", "unirac_nxt"),
        "battery_target_kwh": planset.get("battery_target_kwh", 0),
        "panel_dimensions_in": planset.get("panel_dimensions_in"),
        "battery_brand": planset.get("battery_brand", "auto"),
        "k2_attachment_style": planset.get("k2_attachment_style", "splice_foot"),
    })


# Per Kyle 2026-05-23: known human-error SKUs to filter out of training BOMs
# before computing the diff. These appear on customer quotes by mistake (e.g.,
# orderer added a redundant rail-connector when the K2 Splice Foot already
# covers that function) and would penalize the harness for being correct.
HUMAN_ERROR_BOM_SKUS = {
    "K2 4000051-US",  # K2 Rail Connector — Splice Foot already serves this role
    # K2 4000312 (CROSS CAP - DARK). Per Kyle 2026-05-23: ignore on training BOMs.
    "K2 4000312",
}


def _bucket_bom_items(quote: BomQuote, catalog: Catalog | None) -> tuple[dict[tuple[str, str], list[BomLineItem]], list[str], list[str]]:
    """Group BOM items by (section, category). Returns (buckets, electrical_skus, unclassified_skus)."""
    buckets: dict[tuple[str, str], list[BomLineItem]] = defaultdict(list)
    electrical: list[str] = []
    unclassified: list[str] = []
    for item in quote.line_items:
        if item.sku.strip().upper() in {s.upper() for s in HUMAN_ERROR_BOM_SKUS}:
            continue
        cat = categorize_bom_line(item.sku, item.description, catalog)
        if cat.section == SECTION_ELECTRICAL:
            electrical.append(item.sku)
            continue
        if cat.section == SECTION_OTHER:
            unclassified.append(item.sku)
            continue
        buckets[(cat.section, cat.category)].append(item)
    return buckets, electrical, unclassified


def _bucket_math_lines(lines: list[dict[str, Any]]) -> dict[tuple[str, str], list[dict[str, Any]]]:
    buckets: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for line in lines:
        section = line.get("section", "")
        category = line.get("category", "")
        buckets[(section, category)].append(line)
    return buckets


def _diff_category(
    section: str,
    category: str,
    expected_items: list[BomLineItem],
    computed_items: list[dict[str, Any]],
) -> CategoryDiff:
    expected_qty = sum(i.qty for i in expected_items)
    computed_qty = sum(int(c.get("qty", 0)) for c in computed_items)
    expected_skus = sorted({i.sku for i in expected_items})
    computed_skus = sorted({str(c.get("sku", "")) for c in computed_items if c.get("sku")})
    if not expected_items:
        status = "EXTRA_IN_MATH"
    elif not computed_items:
        status = "MISSING_FROM_MATH"
    elif expected_qty == computed_qty:
        status = "MATCH"
    else:
        status = "QTY_MISMATCH"
    return CategoryDiff(
        section=section,
        category=category,
        expected_qty=expected_qty,
        expected_skus=expected_skus,
        computed_qty=computed_qty,
        computed_skus=computed_skus,
        status=status,
    )


def run_single_order(
    order_number: str,
    bom_pdf: Path,
    planset_inputs_path: Path,
    catalog: Catalog | None,
    scoped_sections: tuple[str, ...] = PHASE_1_SECTIONS,
) -> OrderReport:
    planset = _load_planset_inputs(planset_inputs_path)
    quote = parse_bom_pdf(bom_pdf)

    bom_input = _bom_input_from_planset(planset)
    expand_error: str | None = None
    math_lines: list[dict[str, Any]] = []
    matrix = None
    try:
        matrix = load_customer_matrix_by_slug(bom_input.customer_slug)
    except FileNotFoundError:
        matrix = load_customer_matrix_by_slug("_harness-generic")
    try:
        math_lines = expand_bom(bom_input, matrix=matrix)
    except Exception as exc:  # capture spec gaps as data
        expand_error = f"{type(exc).__name__}: {exc}"

    expected_buckets, electrical_skus, unclassified_skus = _bucket_bom_items(quote, catalog)
    computed_buckets = _bucket_math_lines(math_lines)

    all_keys = set(expected_buckets.keys()) | set(computed_buckets.keys())
    diffs_by_section: dict[str, list[CategoryDiff]] = defaultdict(list)
    for (section, category) in sorted(all_keys):
        if section not in scoped_sections:
            continue
        diff = _diff_category(
            section,
            category,
            expected_buckets.get((section, category), []),
            computed_buckets.get((section, category), []),
        )
        diffs_by_section[section].append(diff)

    return OrderReport(
        order_number=order_number,
        quote_number=quote.quote_number,
        customer=quote.customer,
        job_name=quote.job_name,
        expand_bom_error=expand_error,
        diffs_by_section=dict(diffs_by_section),
        electrical_skus_skipped=electrical_skus,
        unclassified_skus=unclassified_skus,
    )


def render_order_report(report: OrderReport, scoped_sections: tuple[str, ...] = PHASE_1_SECTIONS) -> str:
    lines: list[str] = []
    header = f"Order {report.order_number} — Q{report.quote_number} — {report.customer} ({report.job_name})"
    lines.append(header)
    lines.append("-" * len(header))
    if report.expand_bom_error:
        lines.append(f"  EXPAND_BOM FAILED: {report.expand_bom_error}")
    for section in scoped_sections:
        diffs = report.diffs_by_section.get(section, [])
        if not diffs:
            continue
        lines.append(f"  [{section}]")
        for d in diffs:
            mark = {"MATCH": "OK ", "QTY_MISMATCH": "QTY", "MISSING_FROM_MATH": "MIS", "EXTRA_IN_MATH": "XTR"}.get(d.status, "???")
            lines.append(f"    {mark}  {d.category:<22} expected qty={d.expected_qty:<4} computed={d.computed_qty:<4}  exp_sku={d.expected_skus} math_sku={d.computed_skus}")
    if report.electrical_skus_skipped:
        lines.append(f"  [skipped/electrical] {len(report.electrical_skus_skipped)} SKUs: {report.electrical_skus_skipped}")
    if report.unclassified_skus:
        lines.append(f"  [unclassified]       {len(report.unclassified_skus)} SKUs: {report.unclassified_skus}")
    return "\n".join(lines)
