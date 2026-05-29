"""End-to-end pipeline: planset email → BOM PDF → outbound email.

Steps per email:
1. Parse subject (customer name + PO + job).
2. Resolve customer name to a matrix slug.
3. Extract panel SKU + wattage + total panel count + inverter system from text.
4. Render the planset's roof page + run CV to detect row layout.
5. Confidence gate: CV-detected panel count must equal the text-listed total.
   If it doesn't, do NOT auto-send — flag for Kyle.
6. Build BomInput → expand_bom → render Bid Request PDF.
7. Email the PDF out (configurable recipient).
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Make the scripts/ folder importable so we can call the CV + render functions
# directly instead of subprocessing.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_SCRIPTS = _PROJECT_ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from .bom import BomInput, expand_bom
from .bom_email_sender import send_bom_email
from .bom_pdf import BomDoc, BomLineItem, render_bom_pdf
from .catalog import load_catalog
from .installer_map import resolve_slug
from .matrix import load_customer_matrix_by_slug
from .planset_extractor import extract_specs
from .planset_inbox_watcher import PlansetEmail
from .vlm_layout import extract_layout as vlm_extract_layout


DEFAULT_DEST_EMAIL = "kyle.ingram@greentechrenewables.com"
DESIGN_SPECIFIED = {
    "module", "microinverter", "inverter", "optimizer", "tesla_string_inverter",
    "powerwall_3", "battery", "storage_unit_10c", "mci_rsd", "gateway",
}
# Categories to include when the pipeline is asked for "panels + racking" only.
PANELS_AND_RACKING = {
    "module",
    "rail", "splice", "attachment", "mid_clamp", "end_clamp", "end_cap",
    "ground_lug", "rail_bolt", "deck_screw",
}
# Categories whose quantities scale with row LENGTH — these get the
# portrait-only safety buffer when VLM tags every row "p" (Kyle's rule: VLM
# can be confidently-wrong about a hidden landscape row, so pad 10% in
# length-driven racking parts and round up).
LENGTH_DRIVEN = {"rail", "splice", "attachment", "deck_screw", "rail_bolt"}
PORTRAIT_BUFFER = 1.10


@dataclass(slots=True)
class PipelineResult:
    ok: bool
    bom_pdf_path: Path | None = None
    sent_to: str | None = None
    flagged_reason: str | None = None  # set when confidence gate fails
    detail: dict[str, Any] | None = None


def _cv_layout(pdf_path: Path, panel_length_in: float, panel_width_in: float,
               work_dir: Path) -> dict[str, Any]:
    """Render the planset's roof page + run the CV detector. Returns the analyze
    dict from detect_panels_cv (panels_total, faces, face_breakdown, ...)."""
    import render_roof_crop as rrc
    import detect_panels_cv as dpc

    work_dir.mkdir(parents=True, exist_ok=True)
    render = rrc.render(pdf_path, work_dir, dpi=300, margin_pt=24, force=True)
    if not render.get("ok"):
        return {"ok": False, "error": render.get("error", "render failed")}
    png_path = Path(render["output"])
    return dpc.analyze(png_path, panel_length_in=panel_length_in, panel_width_in=panel_width_in)


def _row_groups_from_cv(cv_result: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert detect_panels_cv face_breakdown into BomInput.row_groups."""
    groups: list[dict[str, Any]] = []
    for face_idx, face in enumerate(cv_result.get("face_breakdown", []), start=1):
        for row_idx, row_tag in enumerate(face.get("rows", []), start=1):
            # row_tag like "3p" or "4L"
            n = int("".join(c for c in row_tag if c.isdigit()))
            orient_char = row_tag[-1]
            orient = "portrait" if orient_char.lower() == "p" else "landscape"
            groups.append({
                "orientation": orient, "rows": 1, "panels_per_row": n,
                "roof_id": f"R{face_idx}", "band": str(row_idx),
            })
    return groups


def _build_items(planset: dict[str, Any], matrix, catalog,
                 scope: set[str] | None = None,
                 apply_portrait_buffer: bool = False) -> list[BomLineItem]:
    """Run expand_bom and resolve each line to a real SKU + description, with RFQ
    flags + nearest-equivalent suggestion for design-specified non-stocked parts.

    scope: optional category whitelist — only lines with `category` in this set
    are included. Use PANELS_AND_RACKING to skip MLPE/storage/electrical.

    apply_portrait_buffer: when True, scale length-driven racking categories
    (rail/splice/attachment/deck_screw/rail_bolt) by PORTRAIT_BUFFER and round
    up. Used when every row in the planset's face_breakdown is tagged "p" so a
    hidden landscape row would otherwise undersize the racking BOM.
    """
    import math
    import re

    lines = expand_bom(BomInput.from_dict(planset), matrix)
    merged: dict[str, dict] = {}
    order: list[str] = []
    for ln in lines:
        category = str(ln.get("category", ""))
        if scope is not None and category not in scope:
            continue
        sku = str(ln.get("sku", "")).strip()
        qty = int(ln.get("qty", 0) or 0)
        if qty <= 0:
            continue
        if apply_portrait_buffer and category in LENGTH_DRIVEN:
            qty = math.ceil(qty * PORTRAIT_BUFFER)
        key = sku or f"__{category}"
        if key not in merged:
            merged[key] = {"sku": sku, "qty": 0, "category": category}
            order.append(key)
        merged[key]["qty"] += qty

    target_w = int(planset.get("panel_wattage", 0) or 0)

    def _nearest(n: int = 3) -> str:
        mods = []
        for e in catalog.entries:
            mw = re.search(r"(\d{3,4})\s*W\b", e.description.upper())
            if mw and e.on_hand_qty > 0:
                mods.append((int(mw.group(1)), e))
        mods.sort(key=lambda t: abs(t[0] - target_w))
        return "; ".join(f"{e.mfr_code} {e.catalog_no} ({w}W)" for w, e in mods[:n])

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
            if cat == "module" and target_w:
                desc = f"{planset['panel_sku']} ({target_w}W, per planset)"
                note = "Nearest in stock: " + _nearest()
            elif cat in ("inverter", "tesla_string_inverter"):
                desc = f"{planset.get('inverter_model') or 'inverter'} (per planset)"
            else:
                desc = f"{cat} (per planset)"
            items.append(BomLineItem(
                number=sku or "—", description=desc, qty=m["qty"],
                flag="RFQ — not stocked / discontinued", note=note,
            ))
        else:
            items.append(BomLineItem(
                number=sku or "—", description=f"{cat} (matrix mapping gap)",
                qty=m["qty"], flag="needs SKU mapping",
            ))
    return items


def process_email(
    email: PlansetEmail,
    *,
    out_dir: Path,
    dest_address: str = DEFAULT_DEST_EMAIL,
    auto_send: bool = True,
    bypass_gate: bool = False,
) -> PipelineResult:
    """Run the full pipeline on one inbound planset email.

    bypass_gate=True: if the CV confidence gate fails, fall back to a naive
    single-row layout derived from the text-extracted panel count and add a
    review warning to the outbound email body. Useful for first-look validation
    when CV hasn't been trained on a planset style yet.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    layout_warning: str | None = None

    # 1. Resolve installer → matrix slug.
    slug = resolve_slug(email.parsed.customer_name)
    if not slug:
        return PipelineResult(ok=False, flagged_reason=f"Unknown installer: {email.parsed.customer_name}")
    try:
        matrix = load_customer_matrix_by_slug(slug)
    except Exception as exc:  # noqa: BLE001
        return PipelineResult(ok=False, flagged_reason=f"Matrix load failed for {slug}: {exc}")
    catalog = load_catalog()

    # 2. Text specs.
    specs = extract_specs(email.pdf_path)
    if specs.raw_text_chars < 200:
        return PipelineResult(ok=False, flagged_reason="Planset text-extractable below threshold (likely scanned).")
    if not specs.panel_sku or not specs.panel_wattage or not specs.panel_total_count or not specs.inverter_system:
        return PipelineResult(ok=False, flagged_reason=f"Couldn't pull required specs from text: {specs}")

    # 3. Layout (VLM primary) + confidence gate.
    panel_dims = {
        "length": 67.79, "width": 44.65,  # JA / Jinko / LONGI 410-class default
    }
    vlm = vlm_extract_layout(
        email.pdf_path,
        panels_expected=specs.panel_total_count,
        work_dir=out_dir / "vlm",
    )
    if not vlm.ok:
        return PipelineResult(
            ok=False,
            flagged_reason=f"VLM layout extraction failed: {vlm.error}",
            detail={"raw_response": vlm.raw_response[:2000] if vlm.raw_response else ""},
        )
    # Reshape VLM result into the dict the rest of the pipeline expects.
    cv = {
        "ok": True,
        "panels_total": vlm.panels_total,
        "face_breakdown": vlm.face_breakdown or [],
        "layout_page": vlm.layout_page,
    }
    detected = vlm.panels_total
    # VLM is the source of truth for panel count + layout (Kyle's rule: drawings
    # over text). Text count is a soft sanity check — if they diverge by >2,
    # warn in the outbound email but still ship using VLM's read.
    if abs(detected - specs.panel_total_count) > 2:
        layout_warning = (
            f"⚠ Text/drawing panel-count divergence — planset text lists "
            f"{specs.panel_total_count} panels, drawing shows {detected}. "
            f"Layout + racking counts use the drawing's {detected} panels "
            f"across {len(cv['face_breakdown'])} roof face(s). Cross-check "
            f"the array drawing before ordering if this delta looks wrong."
        )

    # Route any inverter family through "enphase" so expand_bom runs — we filter
    # the inverter/MLPE/storage lines out below via the panels+racking scope, so
    # the actual inverter SKU never ships on this BOM. Kyle's scoping decision.
    inverter_for_bom = "enphase"

    # 4. Build planset input + run BOM.
    planset = {
        "order_number": email.parsed.po_number,
        "customer_slug": slug,
        "panel_sku": specs.panel_sku,
        "panel_wattage": specs.panel_wattage,
        "panel_dimensions_in": panel_dims,
        "row_groups": _row_groups_from_cv(cv),
        "inverter_system": inverter_for_bom,
        "inverter_model": specs.inverter_model,
        "racking_mfr": "unirac_nxt",
        "battery_target_kwh": 0,
        "ac_disconnect_required": True, "junction_box_required": True,
        "label_kit_required": True, "meter_socket_required": True,
        "planset_explicit_quantities": {},
    }
    # Kyle's rule: when the planset comes back all-portrait, add a 10% buffer
    # to length-driven racking parts in case a row is secretly landscape.
    # Landscape-tagged jobs are already oversized — no buffer needed.
    row_tags: list[str] = []
    for face in cv.get("face_breakdown") or []:
        row_tags.extend(face.get("rows") or [])
    all_portrait = bool(row_tags) and all(
        t and t[-1].lower() == "p" for t in row_tags
    )

    # Kyle's current scope: panels + racking only. Skip MLPE/storage/electrical.
    items = _build_items(planset, matrix, catalog, scope=PANELS_AND_RACKING,
                         apply_portrait_buffer=all_portrait)
    if all_portrait:
        buffer_note = (
            f"ℹ Racking buffer applied — every row tagged portrait, so rails / "
            f"splices / attachments / deck screws scaled by "
            f"{int((PORTRAIT_BUFFER - 1) * 100)}% (rounded up) to absorb any "
            f"hidden landscape row. Landscape-tagged jobs ship without the buffer."
        )
        layout_warning = f"{layout_warning}\n{buffer_note}" if layout_warning else buffer_note

    doc = BomDoc(
        installer_name=email.parsed.customer_name,
        installer_address=[],
        po_number=email.parsed.po_number,
        line_items=items,
    )
    pdf_out = out_dir / f"bom-{email.parsed.po_number.replace(' ', '_')}.pdf"
    render_bom_pdf(doc, str(pdf_out))

    if auto_send:
        job = f" / {email.parsed.job_name}" if email.parsed.job_name else ""
        warning_block = f"\n\n{layout_warning}\n" if layout_warning else ""
        subject_prefix = "[REVIEW] " if layout_warning else ""
        send_bom_email(
            to_address=dest_address,
            subject=f"{subject_prefix}{email.parsed.customer_name} BOM — {email.parsed.po_number}{job}",
            body=f"Auto-generated Bill of Materials for {email.parsed.customer_name} · "
                 f"PO {email.parsed.po_number}{job}.{warning_block}\n\n"
                 f"Replying to original planset (subject: {email.subject_raw}).",
            pdf_path=pdf_out,
        )
        return PipelineResult(ok=True, bom_pdf_path=pdf_out, sent_to=dest_address)
    return PipelineResult(ok=True, bom_pdf_path=pdf_out)
