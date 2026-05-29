"""Practice run: one planset (Claudia Harper) → BOM → Bid Request PDF.
Racking forced to Unirac NXT per Kyle, regardless of what the plan says.
Prints the raw expand_bom lines so gaps are visible."""
from __future__ import annotations

import json

import pypdfium2 as pdfium

from greentech_portal_automation.bom import BomInput, expand_bom
from greentech_portal_automation.bom_pdf import BomDoc, BomLineItem, render_bom_pdf
from greentech_portal_automation.catalog import load_catalog
from greentech_portal_automation.matrix import load_customer_matrix

matrix = load_customer_matrix("data/customer-matrices/dawn-to-dusk.json")
catalog = load_catalog()

planset = {
    "order_number": "Claudia Harper",
    "customer_slug": "dawn-to-dusk",
    "panel_sku": "JINKO JKM425N-54HL4-B",
    "panel_wattage": 425,
    "panel_dimensions_in": {"length": 67.79, "width": 44.65},
    # ASSUMED layout: 12 modules as 2 rows of 6 portrait on one roof (planset
    # geometry not cleanly text-extractable — flag for Kyle / CV layout step).
    "row_groups": [
        {"orientation": "portrait", "rows": 1, "panels_per_row": 6, "roof_id": "R1", "band": "upper"},
        {"orientation": "portrait", "rows": 1, "panels_per_row": 6, "roof_id": "R1", "band": "lower"},
    ],
    "inverter_system": "enphase",
    "inverter_model": "ENPHASE IQ8PLUS-72-2-US",
    "racking_mfr": "unirac_nxt",  # forced per Kyle
    "battery_target_kwh": 0,
    "ac_disconnect_required": True,
    "junction_box_required": True,
    "label_kit_required": True,
    "meter_socket_required": True,
    "planset_explicit_quantities": {"total_attachments": 25},
}

bom_input = BomInput.from_dict(planset)
lines = expand_bom(bom_input, matrix)

print("=== expand_bom raw lines ===")
print(json.dumps(lines, indent=2, default=str))

# Merge lines that resolve to the same SKU (e.g. NXT combo clamp covers both
# mid + end clamp), summing quantity and keeping first-seen order.
merged: dict[str, dict] = {}
order: list[str] = []
for ln in lines:
    sku = str(ln.get("sku", "")).strip()
    qty = int(ln.get("qty", 0) or 0)
    if qty <= 0:
        continue
    key = sku or f"__{ln.get('category', '')}"
    if key not in merged:
        merged[key] = {"sku": sku, "qty": 0, "category": str(ln.get("category", ""))}
        order.append(key)
    merged[key]["qty"] += qty

# Parts that come off the planset design (vs. BOM-derived racking/accessories).
DESIGN_SPECIFIED = {
    "module", "microinverter", "inverter", "optimizer", "tesla_string_inverter",
    "powerwall_3", "battery", "storage_unit_10c", "mci_rsd", "gateway",
}


def _suggest_nearest_modules(target_w: int, n: int = 3) -> str:
    import re
    mods = []
    for e in catalog.entries:
        mw = re.search(r"(\d{3,4})\s*W\b", e.description.upper())
        if mw and e.on_hand_qty > 0:
            mods.append((int(mw.group(1)), e))
    mods.sort(key=lambda t: abs(t[0] - target_w))
    picks = mods[:n]
    return "; ".join(f"{e.mfr_code} {e.catalog_no} ({w}W)" for w, e in picks)


items: list[BomLineItem] = []
for key in order:
    m = merged[key]
    sku = m["sku"]
    cat = m["category"]
    entry = catalog.find_sku(sku) if sku else None
    if entry:
        items.append(BomLineItem(number=sku or "—", description=entry.description, qty=m["qty"]))
    elif cat in DESIGN_SPECIFIED:
        # Design-specified part we don't carry → send with an RFQ flag (#1) +
        # a nearest-in-stock suggestion for modules (#2). Never silently swap.
        note = None
        if cat == "module":
            note = "Nearest in stock: " + _suggest_nearest_modules(int(planset.get("panel_wattage", 0)))
            desc = f"PV module {planset.get('panel_wattage', '')}W (per planset)"
        else:
            desc = f"{cat} (per planset)"
        items.append(BomLineItem(number=sku or "—", description=desc, qty=m["qty"],
                                  flag="RFQ — not stocked / discontinued", note=note))
    else:
        # BOM-derived line with no SKU = our matrix mapping gap (alert, not RFQ).
        items.append(BomLineItem(number=sku or "—", description=f"{cat} (matrix mapping gap)",
                                  qty=m["qty"], flag="needs SKU mapping"))

doc = BomDoc(
    installer_name="Dawn to Dusk",
    installer_address=[],
    po_number="Claudia Harper",
    line_items=items,
)
render_bom_pdf(doc, "reports/claudia-bom.pdf")
img = pdfium.PdfDocument("reports/claudia-bom.pdf")[0].render(scale=2.0).to_pil()
img.save("reports/claudia-bom.png")
print("\n=== rendered reports/claudia-bom.pdf + .png ===")
