"""Auto-generate minimal planset-input fixtures from BOM PDFs.

For each <name> Quote.pdf in the given folder, this script:
  - Parses the BOM
  - Finds module line items → panel SKU, count, wattage
  - Finds inverter line items → infers inverter_system + counts
  - Writes a minimal fixture JSON with panels + inverter info only (no racking
    or storage — those are out of scope for Round 2 per Kyle's 2026-05-22 ask).

Output: tests/fixtures/planset-inputs/<name>.json
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from greentech_portal_automation.bom_pdf_parser import BomLineItem, parse_bom_pdf


DEFAULT_FOLDER = Path(r"C:\Users\kylei\Box\000 - DFW Customers\Kyle Ingram\Ai project")
DEFAULT_FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "planset-inputs"
DEFAULT_PLANSET_DUMP = Path(__file__).resolve().parent.parent / "reports" / "plansets-batch3.txt"

# Panel SKU patterns the BOM parser exposes — first match wins.
PANEL_PATTERNS = [
    (re.compile(r"AMPS[-_]?(\d+)[A-Z_]*", re.I), 67.80, 44.65),  # AMPS Solar AMPS-410P-54BB
    (re.compile(r"LR\d-\d+[A-Z]+-(\d+)M", re.I), 67.80, 44.65),  # LONGI LR5-54HPB-410M
    (re.compile(r"JAM\d+S\d+-(\d+)", re.I), 67.80, 44.65),  # JA Solar JAM54S31-405/MR
    (re.compile(r"SIL\d+QD", re.I), 67.75, 44.60),  # SILFAB SIL440QD
    (re.compile(r"Q\.PEAK", re.I), 74.00, 41.10),  # QCells Q.PEAK
]

# Inverter SKU substring → (inverter_system, category, watt_rating)
INVERTER_PATTERNS = [
    ("D600-M2A", "duracell", "duracell_d600", 450),
    ("D350-M1A", "duracell", "duracell_d350", 350),
    ("IQ8", "enphase", "microinverter", 384),
    ("U650", "solaredge", "optimizer", 650),
    ("USE11400H", "solaredge", "inverter", 11400),
    ("TESLA 7600", "tesla_string", "tesla_string_inverter", 7600),
    ("TESLA 3800", "tesla_string", "tesla_string_inverter", 3800),
    ("1538000", "tesla_string", "tesla_string_inverter", 7600),
]

# Racking SKU/description fragments → racking_mfr enum
RACKING_PATTERNS = [
    ("XR10", "ironridge_xr10"),
    ("XR-10", "ironridge_xr10"),
    ("HALO ULTRA GRIP", "ironridge_xr10"),
    ("HALO-ULTRAGRIP", "ironridge_xr10"),
    ("QM-HUG", "ironridge_xr10"),
    ("UFO-END", "ironridge_xr10"),
    ("UMOUNT", "unirac_nxt"),
    ("NXT UMOUNT", "unirac_nxt"),
    ("168RLD", "unirac_nxt"),
    ("STRONGHOLD BUTYL", "unirac_nxt"),
    ("SOLARMOUNT", "unirac_solarmount"),
    ("K2 SYSTEMS", "k2_crossrail"),
    ("CR 44-X", "k2_crossrail"),
    ("SPLICE FOOT", "k2_crossrail"),
]


def _infer_racking_mfr(line_items) -> str:
    """Scan all BOM line items for racking SKU/description fragments; default unirac_nxt.

    NXT combo-clamp variant is detected when both UMOUNT (NXT rail) and COMBO CLAMP appear,
    since combo clamps depart from the v2 spec (mid+end bundled into a single SKU)."""
    has_combo_clamp = any("COMBO CLAMP" in (li.sku + " " + li.description).upper() for li in line_items)
    for li in line_items:
        text = (li.sku + " " + li.description).upper()
        for needle, mfr in RACKING_PATTERNS:
            if needle in text:
                if mfr == "unirac_nxt" and has_combo_clamp:
                    return "unirac_nxt_combo"
                return mfr
    return "unirac_nxt"


def _parse_planset_dump(dump_path: Path) -> dict[str, dict]:
    """Parse the bulk-extracted planset text dump into a per-order dict.

    Extracts: panel count, panel SKU, panel dimensions, per-roof module counts.
    Robust to noisy table extraction — uses regex patterns over the raw text.
    """
    if not dump_path.exists():
        return {}
    text = dump_path.read_text(encoding="utf-8")
    sections = re.split(r"={60,}\nORDER ([^\n]+?)\s+\([^)]+\)\n={60,}", text)
    # sections[0] is preamble, then alternating (order_name, content)
    by_order: dict[str, dict] = {}
    for i in range(1, len(sections), 2):
        if i + 1 >= len(sections):
            break
        order_name = sections[i].strip()
        body = sections[i + 1]
        info: dict[str, object] = {}
        # Panel count — try a cascade of patterns; first hit wins.
        count_patterns = [
            r"NUMBER OF MODULES\s*=\s*(\d+)",
            r"PV MODULE\s*\((\d+)\)\s+AMPS",
            r"\((\d+)\)\s+AMPS[-_\s]?(?:SOLAR\s+)?AMPS",  # "(63) AMPS SOLAR AMPS-..."
            r"SOLAR\s+PV\s+MODULES?\s+(\d+)\s+AMPS",
            r"\((\d+)\s*\)\s*AMPS",
        ]
        for pat in count_patterns:
            m = re.search(pat, body, re.I)
            if m:
                info["module_count"] = int(m.group(1))
                break
        # Panel SKU
        if m := re.search(r"MODULE TYPE\s*=\s*([A-Z0-9_\-]+)", body, re.I):
            info["panel_sku"] = m.group(1).strip()
        elif m := re.search(r"(AMPS[-_]\d+[A-Z]?[-_]?\d*[A-Z]*)", body, re.I):
            info["panel_sku"] = m.group(1).strip()
        # Panel dimensions
        if m := re.search(r"PANEL DIMENSIONS\s*([\d.]+)\s*x\s*([\d.]+)", body, re.I):
            info["panel_length"] = float(m.group(1))
            info["panel_width"] = float(m.group(2))
        elif m := re.search(r"MODULE DIMENSIONS\s*=\s*([\d.]+)\s*x?\s*([\d.]+)", body, re.I):
            info["panel_length"] = float(m.group(1))
            info["panel_width"] = float(m.group(2))
        # Per-roof module counts ("ROOF SECTION N\nMODULE: X")
        roof_counts = []
        for m in re.finditer(r"ROOF SECTION\s+\d+\s*\n[\s\S]{0,80}?MODULE:\s*(\d+)", body):
            roof_counts.append(int(m.group(1)))
        if roof_counts:
            info["roof_module_counts"] = roof_counts
        by_order[order_name] = info
    return by_order


def _row_groups_from_planset(planset_info: dict, fallback_count: int) -> list[dict]:
    counts = planset_info.get("roof_module_counts") or [planset_info.get("module_count") or fallback_count]
    groups = []
    for i, c in enumerate(counts, start=1):
        if c <= 0:
            continue
        groups.append({"orientation": "portrait", "rows": 1, "panels_per_row": c, "roof_id": f"R{i}"})
    return groups or [{"orientation": "portrait", "rows": 1, "panels_per_row": fallback_count, "roof_id": "R1"}]


def _module_match(sku: str) -> tuple[float, float] | None:
    for pattern, length, width in PANEL_PATTERNS:
        if pattern.search(sku):
            return length, width
    return None


def _watt_from_description(li: BomLineItem) -> int | None:
    m = re.search(r"(\d{3,4})\s*W", li.description.upper())
    return int(m.group(1)) if m else None


def _watt_from_sku(sku: str) -> int | None:
    # Common patterns: AMPS-410P-54BB → 410; LR5-54HPB-410M → 410
    m = re.search(r"-(\d{3,4})[A-Z]", sku.upper())
    return int(m.group(1)) if m else None


def autogen_one(bom_path: Path, out_dir: Path, planset_info: dict | None) -> dict[str, Any] | None:
    quote = parse_bom_pdf(bom_path)
    if not quote.line_items:
        return None

    # Find module line from BOM (some BOMs include panels, others are racking-only).
    module_line = None
    panel_dim = None
    for li in quote.line_items:
        dim = _module_match(li.sku)
        if dim is not None:
            if module_line is None or li.qty > module_line.qty:
                module_line = li
                panel_dim = dim

    # If BOM has no panels (Round 2 batch is racking-only quotes), derive from planset.
    if module_line is None:
        if not planset_info or not planset_info.get("module_count"):
            return None
        panel_sku = planset_info.get("panel_sku", "UNKNOWN")
        panel_wattage = _watt_from_sku(panel_sku) or 0
        module_count = planset_info["module_count"]
        if panel_dim is None and planset_info.get("panel_length") and planset_info.get("panel_width"):
            panel_dim = (planset_info["panel_length"], planset_info["panel_width"])
        if panel_dim is None:
            # Fall back to AMPS Solar dimensions (most common in batch 2)
            panel_dim = (67.80, 44.65)
    else:
        panel_sku = module_line.sku
        panel_wattage = _watt_from_description(module_line) or _watt_from_sku(module_line.sku) or 0
        module_count = module_line.qty
        if panel_dim is None and planset_info and planset_info.get("panel_length") and planset_info.get("panel_width"):
            panel_dim = (planset_info["panel_length"], planset_info["panel_width"])

    # Find inverter lines from BOM (may be empty for racking-only quotes).
    inverter_system = "enphase"  # default — won't be diffed in panels+racking scope
    inverter_lines: list[tuple[str, int]] = []
    for li in quote.line_items:
        for needle, isys, category, _w in INVERTER_PATTERNS:
            if needle in li.sku.upper() or needle in li.description.upper():
                inverter_lines.append((category, li.qty))
                inverter_system = isys
                break

    row_groups = _row_groups_from_planset(planset_info or {}, module_count)
    racking_mfr = _infer_racking_mfr(quote.line_items)

    name = bom_path.stem.replace(" Quote", "").replace(" QUOTE", "").strip()
    fixture = {
        "order_number": name,
        "customer_slug": "dawn-to-dusk-solar",
        "panel_sku": panel_sku,
        "panel_wattage": panel_wattage,
        "panel_dimensions_in": {"length": panel_dim[0], "width": panel_dim[1]} if panel_dim else None,
        "row_groups": row_groups,
        "inverter_system": inverter_system,
        "racking_mfr": racking_mfr,
        "battery_target_kwh": 0,
        "planset_explicit_quantities": {
            "module_count": module_count,
            "row_count_per_roof": [g["panels_per_row"] for g in row_groups],
            "inverter_lines_from_bom": [{"category": cat, "qty": qty} for cat, qty in inverter_lines],
        },
        "_notes": f"AUTOGEN from BOM {bom_path.name}. Round 2 scope = panels + racking. Panel count derived from {'BOM' if module_line else 'planset'}; per-roof layout is best-guess (1xN per roof) from planset roof table.",
    }

    out_path = out_dir / f"{name}.json"
    out_path.write_text(json.dumps(fixture, indent=2), encoding="utf-8")
    return fixture


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--folder", default=str(DEFAULT_FOLDER))
    parser.add_argument("--out-dir", default=str(DEFAULT_FIXTURES))
    parser.add_argument("--planset-dump", default=str(DEFAULT_PLANSET_DUMP), help="Planset text dump path produced by bulk_extract_plansets.py")
    args = parser.parse_args(argv)

    folder = Path(args.folder)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    planset_by_order = _parse_planset_dump(Path(args.planset_dump))
    print(f"Parsed planset dump: {len(planset_by_order)} orders")

    bom_files = sorted(
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() == ".pdf" and "planset" not in p.stem.lower()
    )
    print(f"Found {len(bom_files)} BOM PDFs in {folder}")
    generated: list[str] = []
    for path in bom_files:
        name = path.stem.replace(" Quote", "").replace(" QUOTE", "").strip()
        try:
            fixture = autogen_one(path, out_dir, planset_by_order.get(name))
        except Exception as exc:
            print(f"  [error] {path.name}: {exc}")
            continue
        if fixture is None:
            print(f"  [skip]  {path.name}: no module line + no planset data")
            continue
        print(f"  [ok]    {name:<25} panels={fixture['planset_explicit_quantities']['module_count']}  watts={fixture['panel_wattage']}  racking={fixture['racking_mfr']}  roofs={fixture['planset_explicit_quantities']['row_count_per_roof']}")
        generated.append(name)
    print(f"\nGenerated {len(generated)} fixtures.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
