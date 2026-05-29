"""Demonstrate the full inverter+storage+accessory pipeline on Castro.

Combines:
  vlm_bom_reader.read_planset_bom()    - reads planset BOM page directly
  accessory_rules.derive_accessories() - adds missing-by-design accessories
                                          (Q-cables, modems, label kits, etc.)

Prints the merged BOM. Useful for Kyle to see what the pipeline can produce
before he provides D2D-preferred SKUs for matrix swap.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        if k and k.strip() not in os.environ:
            os.environ[k.strip()] = v.strip().strip('"').strip("'")


_load_dotenv(PROJECT_ROOT / ".env")

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

from greentech_portal_automation.accessory_rules import derive_accessories  # noqa: E402
from greentech_portal_automation.vlm_bom_reader import read_planset_bom  # noqa: E402


_FAMILY_FROM_KEYWORDS = {
    "enphase": ["enphase", "iq8", "envoy"],
    "solaredge": ["solaredge"],
    "tesla_string": ["1538000", "tesla solar", "tesla 7.6"],
    "duracell": ["duracell", "d600", "d350"],
}


def _detect_inverter_family(lines) -> str | None:
    for ln in lines:
        if ln.category not in ("microinverter", "string_inverter"):
            continue
        text = (ln.description + " " + ln.sku).lower()
        for family, kws in _FAMILY_FROM_KEYWORDS.items():
            if any(k in text for k in kws):
                return family
    return None


def main(planset_pdf: str) -> int:
    work = PROJECT_ROOT / "reports/planset-pipeline/full-bom-test"
    print(f"Reading planset BOM from: {planset_pdf}")
    result = read_planset_bom(planset_pdf, work_dir=work / Path(planset_pdf).stem)
    if not result.ok:
        print(f"FAILED: {result.error}")
        return 1
    print(f"BOM page: {result.bom_page}")
    print(f"Lines extracted: {len(result.lines)}")
    print()

    bom_lines = result.lines
    panel_count = sum(ln.qty for ln in bom_lines if ln.category == "module")
    inverter_count = sum(ln.qty for ln in bom_lines
                         if ln.category in ("microinverter", "string_inverter"))
    storage_count = sum(ln.qty for ln in bom_lines if ln.category == "battery")
    family = _detect_inverter_family(bom_lines)

    print(f"=== Detected configuration ===")
    print(f"  panel_count    : {panel_count}")
    print(f"  inverter_count : {inverter_count}")
    print(f"  storage_count  : {storage_count}")
    print(f"  inverter_family: {family}")
    print()

    print(f"=== Planset BOM lines ({len(bom_lines)}) ===")
    for ln in bom_lines:
        print(f"  [{ln.category:20s}] {ln.qty:3d}x  {ln.sku or '(no sku)':30s}  {ln.description[:50]}")

    cats_present = {ln.category for ln in bom_lines}
    accessories = derive_accessories(
        inverter_family=family or "enphase",
        panel_count=panel_count,
        inverter_count=inverter_count,
        storage_count=storage_count,
        bom_categories_present=cats_present,
    )
    print()
    print(f"=== Derived accessories ({len(accessories)}) ===")
    for acc in accessories:
        marker = "*ADDED*" if acc.category not in cats_present else "(merge)"
        print(f"  [{acc.category:20s}] {acc.qty:3d}x  {marker:8s}  {acc.description}")

    print()
    print(f"=== Merged total: {len(bom_lines) + len(accessories)} line items ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1
                          else "reports/planset-pipeline/attachments/3447_Martha_Castro_Planset.pdf"))
