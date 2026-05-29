from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from greentech_portal_automation.catalog import load_catalog
from greentech_portal_automation.harness import (
    PANELS_AND_RACKING_SECTIONS,
    PHASE_1_SECTIONS,
    RACKING_ONLY_SECTIONS,
    HarnessReport,
    render_order_report,
    run_single_order,
)


PAIRS_DIRS = [
    Path(r"C:\Users\kylei\Box\000 - DFW Customers\Kyle Ingram\Plansets and BOMs"),
    Path(r"C:\Users\kylei\Box\000 - DFW Customers\Kyle Ingram\Ai project"),
]
FIXTURES_DIR = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "planset-inputs"
REPORTS_DIR = Path(__file__).resolve().parent.parent / "reports"
DEFAULT_CATALOG = Path(r"C:\Users\kylei\Downloads\Cost Price Qty.xlsx")


def _normalize_stem(stem: str) -> str:
    """Strip 'PLANSET'/'Planset'/'QUOTE'/'Quote' suffixes (case-insensitive) so name-based
    pairs and order-number pairs both resolve to the same key. Examples:
      'Alexe Perez Planset' -> 'Alexe Perez'
      'Alexe Perez Quote' -> 'Alexe Perez'
      '1063652 PLANSET' -> '1063652'
      '1063652' -> '1063652'
    """
    import re
    return re.sub(r"\s*(planset|quote)\s*$", "", stem, flags=re.IGNORECASE).strip()


def _find_bom_pdf(pairs_dir: Path, order_id: str) -> Path | None:
    """Find the BOM PDF for a given normalized order ID. Tries multiple naming conventions."""
    candidates = [
        pairs_dir / f"{order_id}.pdf",
        pairs_dir / f"{order_id}.PDF",
        pairs_dir / f"{order_id} Quote.pdf",
        pairs_dir / f"{order_id} Quote.PDF",
        pairs_dir / f"{order_id} quote.pdf",
    ]
    for c in candidates:
        if c.exists():
            return c
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run BOM harness across paired planset+BOM fixtures")
    parser.add_argument("--pairs-dir", action="append", default=None, help="Folder with <order>.pdf + <order> PLANSET.pdf — repeatable")
    parser.add_argument("--fixtures-dir", default=str(FIXTURES_DIR), help="Folder with <order>.json planset inputs")
    parser.add_argument("--catalog", default=str(DEFAULT_CATALOG), help="Path to Cost Price Qty xlsx")
    parser.add_argument("--orders", nargs="*", help="Specific order numbers to run (default: all with both pair files + fixture)")
    parser.add_argument("--scope", choices=["all", "panels-racking", "racking-only"], default="all", help="Section filter for the diff (default: all 4 sections)")
    parser.add_argument("--out", default=str(REPORTS_DIR / "gap-report.json"), help="JSON detail output path")
    args = parser.parse_args(argv)

    pairs_dirs = [Path(p) for p in (args.pairs_dir or [str(d) for d in PAIRS_DIRS])]
    fixtures_dir = Path(args.fixtures_dir)
    catalog_path = Path(args.catalog)

    catalog = load_catalog(catalog_path) if catalog_path.exists() else None
    if catalog is None:
        print(f"[warn] catalog not found at {catalog_path} — categorization will use BOM descriptions only", file=sys.stderr)

    order_to_dir: dict[str, Path] = {}
    for pdir in pairs_dirs:
        for order_id in _discover_orders(pdir, fixtures_dir):
            if order_id not in order_to_dir:  # first-folder wins on duplicates
                order_to_dir[order_id] = pdir

    available_orders = sorted(order_to_dir.keys())
    if args.orders:
        targets = [o for o in args.orders if o in available_orders]
        missing = [o for o in args.orders if o not in available_orders]
        if missing:
            print(f"[warn] missing pair or fixture for: {missing}", file=sys.stderr)
    else:
        targets = available_orders

    if not targets:
        print("[error] no runnable orders found", file=sys.stderr)
        return 1

    harness = HarnessReport()
    for order_number in targets:
        pairs_dir = order_to_dir[order_number]
        bom_pdf = _find_bom_pdf(pairs_dir, order_number)
        if bom_pdf is None:
            print(f"[warn] no BOM PDF found for {order_number} in {pairs_dir}", file=sys.stderr)
            continue
        planset_input = fixtures_dir / f"{order_number}.json"
        # Per-fixture scope override: fixture JSON may set "bom_scope" to "panels-racking"
        # or "racking-only" (used for autogen Round 2 fixtures whose BOM only lists racking).
        # CLI --scope wins if set to a non-default value; otherwise honor the fixture's hint.
        fixture_scope = None
        try:
            fixture_scope = json.loads(planset_input.read_text(encoding="utf-8")).get("bom_scope")
        except Exception:
            pass
        effective_scope = args.scope if args.scope != "all" else (fixture_scope or "all")
        if effective_scope == "racking-only":
            scoped = RACKING_ONLY_SECTIONS
        elif effective_scope == "panels-racking":
            scoped = PANELS_AND_RACKING_SECTIONS
        else:
            scoped = PHASE_1_SECTIONS
        report = run_single_order(order_number, bom_pdf, planset_input, catalog, scoped_sections=scoped)
        harness.orders.append(report)
        print(render_order_report(report, scoped_sections=scoped))
        print()

    summary = harness.summary()
    print("=" * 70)
    print("HARNESS SUMMARY")
    print("=" * 70)
    print(json.dumps(summary, indent=2))

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({
        "summary": summary,
        "orders": [_order_as_dict(o) for o in harness.orders],
    }, indent=2), encoding="utf-8")
    print(f"\n[wrote] {out_path}")
    return 0


def _discover_orders(pairs_dir: Path, fixtures_dir: Path) -> list[str]:
    if not pairs_dir.exists() or not fixtures_dir.exists():
        return []
    bom_stems = {
        _normalize_stem(p.stem)
        for p in pairs_dir.iterdir()
        if p.is_file() and p.suffix.lower() == ".pdf" and "planset" not in p.stem.lower()
    }
    fixture_stems = {p.stem for p in fixtures_dir.glob("*.json")}
    return sorted(bom_stems & fixture_stems)


def _order_as_dict(o) -> dict:
    return {
        "order_number": o.order_number,
        "quote_number": o.quote_number,
        "customer": o.customer,
        "job_name": o.job_name,
        "fully_matched": o.fully_matched,
        "expand_bom_error": o.expand_bom_error,
        "diffs_by_section": {
            s: [{
                "section": d.section,
                "category": d.category,
                "status": d.status,
                "expected_qty": d.expected_qty,
                "computed_qty": d.computed_qty,
                "expected_skus": d.expected_skus,
                "computed_skus": d.computed_skus,
            } for d in diffs]
            for s, diffs in o.diffs_by_section.items()
        },
        "electrical_skus_skipped": o.electrical_skus_skipped,
        "unclassified_skus": o.unclassified_skus,
    }


if __name__ == "__main__":
    raise SystemExit(main())
