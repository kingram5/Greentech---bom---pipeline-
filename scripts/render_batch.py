"""Generate BOMs for 5 jobs from the practice batch. Racking forced to Unirac NXT.
Renders reports/bom-<name>.{pdf,png} + prints a per-job line summary.
Row layouts are best-effort assumptions (planset geometry not cleanly text-extractable)."""
from __future__ import annotations

import re

import pypdfium2 as pdfium

from greentech_portal_automation.bom import BomInput, expand_bom
from greentech_portal_automation.bom_pdf import BomDoc, BomLineItem, render_bom_pdf
from greentech_portal_automation.catalog import load_catalog
from greentech_portal_automation.matrix import load_customer_matrix

matrix = load_customer_matrix("data/customer-matrices/dawn-to-dusk.json")
catalog = load_catalog()

DESIGN_SPECIFIED = {
    "module", "microinverter", "inverter", "optimizer", "tesla_string_inverter",
    "powerwall_3", "battery", "storage_unit_10c", "mci_rsd", "gateway",
}
JINKO = {"length": 67.79, "width": 44.65}
JA = {"length": 67.80, "width": 44.65}
LONGI = {"length": 67.80, "width": 44.65}

# 3 new SolarEdge jobs. Rows are (orientation, panels) tuples from Kyle's layouts.
P = "portrait"
L = "landscape"
JOBS = [
    {"po": "Mary Pena", "panel_sku": "JA SOLAR JAM54S31-405/MR", "panel_wattage": 405, "panel_dimensions_in": JA,
     "inverter_system": "solaredge", "inverter_model": "SOLAREDGE SE5700H-USMNUBL75", "optimizer_model": "SOLAREDGE U650",
     "rows": [(P, 2), (P, 2), (P, 2), (P, 2), (L, 5), (L, 3)]},  # 16 mods
    {"po": "David Whitaker", "panel_sku": "JINKO JKM425N-54HL4-B", "panel_wattage": 425, "panel_dimensions_in": JINKO,
     "inverter_system": "solaredge", "inverter_model": "SOLAREDGE USE10000H-USMNBL75", "optimizer_model": "SOLAREDGE U650",
     "rows": [(P, 6), (P, 9), (P, 4), (P, 4), (P, 2), (L, 1), (L, 4)]},  # 30 mods
    {"po": "Rusty Cope", "panel_sku": "JINKO JKM425N-54HL4-B", "panel_wattage": 425, "panel_dimensions_in": JINKO,
     "inverter_system": "solaredge", "inverter_model": "SOLAREDGE SE7600H + SE5700H (2 inverters)", "optimizer_model": "SOLAREDGE U650",
     "rows": [(L, 2), (L, 10), (L, 13), (L, 9), (L, 8)],  # 42 mods, all landscape
     "_notes": "Also has 10kWh SolarEdge battery (BAT-10K1PS0B-02). Not modeled."},
]


def _suggest_modules(target_w: int, n: int = 3) -> str:
    mods = []
    for e in catalog.entries:
        mw = re.search(r"(\d{3,4})\s*W\b", e.description.upper())
        if mw and e.on_hand_qty > 0:
            mods.append((int(mw.group(1)), e))
    mods.sort(key=lambda t: abs(t[0] - target_w))
    return "; ".join(f"{e.mfr_code} {e.catalog_no} ({w}W)" for w, e in mods[:n])


def build_items(job: dict) -> list[BomLineItem]:
    planset = {
        "order_number": job["po"], "customer_slug": "dawn-to-dusk",
        "panel_sku": job["panel_sku"], "panel_wattage": job["panel_wattage"],
        "panel_dimensions_in": job["panel_dimensions_in"],
        "row_groups": [{"orientation": orient, "rows": 1, "panels_per_row": n, "roof_id": "R1", "band": str(i)}
                       for i, (orient, n) in enumerate(job["rows"])],
        "inverter_system": job["inverter_system"], "inverter_model": job["inverter_model"],
        "racking_mfr": "unirac_nxt", "battery_target_kwh": 0,
        "ac_disconnect_required": True, "junction_box_required": True,
        "label_kit_required": True, "meter_socket_required": True,
        "planset_explicit_quantities": {},
    }
    lines = expand_bom(BomInput.from_dict(planset), matrix)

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

    items: list[BomLineItem] = []
    for key in order:
        m = merged[key]
        sku, cat = m["sku"], m["category"]
        entry = catalog.find_sku(sku) if sku else None
        if entry:
            items.append(BomLineItem(number=sku or "—", description=entry.description, qty=m["qty"]))
            continue
        if cat in DESIGN_SPECIFIED:
            note = None
            if cat == "module":
                desc = f"{job['panel_sku']} ({job['panel_wattage']}W, per planset)"
                note = "Nearest in stock: " + _suggest_modules(job["panel_wattage"])
            elif cat in ("inverter", "tesla_string_inverter"):
                desc = f"{job.get('inverter_model', 'inverter')} (per planset)"
            elif cat == "optimizer":
                desc = f"{job.get('optimizer_model', 'optimizer')} (per planset)"
            else:
                desc = f"{cat} (per planset)"
            items.append(BomLineItem(number=sku or "—", description=desc, qty=m["qty"],
                                     flag="RFQ — not stocked / discontinued", note=note))
        else:
            items.append(BomLineItem(number=sku or "—", description=f"{cat} (matrix mapping gap)",
                                     qty=m["qty"], flag="needs SKU mapping"))
    return items


for job in JOBS:
    items = build_items(job)
    doc = BomDoc(installer_name="Dawn to Dusk", installer_address=[], po_number=job["po"], line_items=items)
    stem = "bom-" + job["po"].lower().replace(" ", "-")
    pdf_path = f"reports/{stem}.pdf"
    render_bom_pdf(doc, pdf_path)
    pdfium.PdfDocument(pdf_path)[0].render(scale=2.0).to_pil().save(f"reports/{stem}.png")
    rfq = sum(1 for i in items if i.flag)
    print(f"{job['po']:18s} {len(items):2d} lines, {rfq} RFQ  -> reports/{stem}.png")
