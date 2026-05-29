from __future__ import annotations

from dataclasses import dataclass, field
from math import ceil
from pathlib import Path
from typing import Any

from .matrix import load_customer_matrix_by_slug
from .models import CustomerMatrix


RACKING_RAIL_LENGTH_FT = {
    "ironridge_xr10": 14.0,
    "unirac_solarmount": 14.0,
    "unirac_nxt": 15.4,
    "unirac_nxt_combo": 15.4,  # NXT 185" rail variant with combo clamps (mid+end bundled)
    "k2_crossrail": 14.333,  # K2 CR 44-X = 172 in / 12
    "k2_crossrail_deck": 14.333,  # K2 deck-mount variant for low-slope rolled comp roofs
}

# K2 racking and Unirac NXT-combo depart from the IronRidge/Unirac classic model:
#  - K2 Splice Foot XL is the roof attachment AND splices rails in one part (skip splice line)
#  - K2/NXT-combo Combo Clamp acts as both mid and end clamp (combined into mid_clamp total)
#  - K2: End Cap is a separate SKU, qty = end-clamp count (1-to-1)
#  - K2: T-bolt count tracks attachments, not rails
RACKING_STYLE = {
    "ironridge_xr10": "two_piece",
    "unirac_solarmount": "two_piece",
    "unirac_nxt": "two_piece",
    "unirac_nxt_combo": "combo_clamp",  # combo clamp variant — mid+end bundled, splice still separate
    "k2_crossrail": "k2_combined",
    "k2_crossrail_deck": "k2_combined",
}

# Max distance between roof attachments along each rail run (inches).
# K2 + Unirac NXT-combo plansets observed in fixture set call out 48" max spacing;
# IronRidge/Unirac-classic default to 72" per the v2 spec.
RACKING_ATTACHMENT_SPACING_IN = {
    "ironridge_xr10": 72.0,
    "unirac_solarmount": 72.0,
    "unirac_nxt": 72.0,
    "unirac_nxt_combo": 48.0,
    "k2_crossrail": 48.0,
    "k2_crossrail_deck": 48.0,
}


@dataclass(slots=True)
class BomInput:
    customer_slug: str
    panel_sku: str
    panel_wattage: float
    row_groups: list[dict[str, Any]] = field(default_factory=list)
    inverter_system: str = "enphase"
    racking_mfr: str = "unirac_nxt"
    battery_target_kwh: float = 0.0
    # Actual panel dimensions in inches, read off the planset spec sheet. Optional —
    # falls back to spec defaults (74 landscape long edge, 41.1 portrait short edge)
    # only when not provided. Real panels vary: LONGI 410W is 67.80 x 44.65, QCells is
    # 74.00 x 41.10, JA Solar 405W is 67.80 x 44.65, SILFAB 440 is 67.75 x 44.60.
    panel_dimensions_in: dict[str, float] | None = None
    # Battery brand override. Tesla PW3 can be paired with Enphase or SolarEdge inverters
    # as a standalone storage add-on (per Kyle 2026-05-23). When this is set, the storage
    # section uses the Tesla PW3 path regardless of inverter_system. Default "auto" means
    # use the inverter's native storage (Enphase IQ Battery, SolarEdge Energy Bank, etc.).
    battery_brand: str = "auto"  # "auto" | "tesla_pw3" | "enphase" | "solaredge"
    # K2 attachment style. Splice Foot XL (4000300) bundles deck screws into the kit;
    # Multi Mount Kit (4000282) requires K2 4000310 deck screws emitted separately
    # at 6 per attachment (per Kyle 2026-05-23). Default "splice_foot" matches 1063652-style
    # plansets; set to "multi_mount" for 1116114-style.
    k2_attachment_style: str = "splice_foot"  # "splice_foot" | "multi_mount"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BomInput":
        dims = data.get("panel_dimensions_in")
        return cls(
            customer_slug=str(data.get("customer_slug", "")).strip(),
            panel_sku=str(data.get("panel_sku", "")).strip(),
            panel_wattage=float(data.get("panel_wattage", 0.0)),
            row_groups=[dict(group) for group in data.get("row_groups", [])],
            inverter_system=str(data.get("inverter_system", "enphase")).strip().lower(),
            racking_mfr=str(data.get("racking_mfr", "unirac_nxt")).strip().lower(),
            battery_target_kwh=float(data.get("battery_target_kwh", 0.0)),
            panel_dimensions_in=dict(dims) if dims else None,
            battery_brand=str(data.get("battery_brand", "auto")).strip().lower(),
            k2_attachment_style=str(data.get("k2_attachment_style", "splice_foot")).strip().lower(),
        )

    @classmethod
    def from_json(cls, path: str | Path) -> "BomInput":
        import json

        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def _ensure_row_groups(bom: BomInput) -> list[dict[str, Any]]:
    if not bom.row_groups:
        raise ValueError("row_groups is required for BOM expansion")
    normalized = []
    for index, group in enumerate(bom.row_groups, start=1):
        orientation = str(group.get("orientation", "")).strip().lower()
        if orientation not in {"landscape", "portrait"}:
            raise ValueError(f"row_group {index} has invalid orientation: {orientation!r}")
        rows = int(group.get("rows", 0))
        panels_per_row = int(group.get("panels_per_row", 0))
        if rows <= 0 or panels_per_row <= 0:
            raise ValueError(f"row_group {index} must have positive rows and panels_per_row")
        # gaps_over_1ft = number of gaps > 1ft between panels within this group's rows
        # (e.g., skipped positions for vent stacks, dormers). Drives Q-seal count on
        # Enphase systems. Default 0 — populated from planset layout when known.
        gaps_over_1ft = int(group.get("gaps_over_1ft", 0))
        normalized.append({
            "orientation": orientation,
            "rows": rows,
            "panels_per_row": panels_per_row,
            "gaps_over_1ft": gaps_over_1ft,
        })
    return normalized


def _row_total_panels(group: dict[str, Any]) -> int:
    return int(group["rows"]) * int(group["panels_per_row"])


def _row_length_in(group: dict[str, Any], panel_dimensions_in: dict[str, float] | None = None) -> float:
    """Row length in inches, matching Kyle's racking calculator formula:
        row_length = panels × (module_dim + 1) + 1
    The +1 per panel accounts for the inter-panel gap (~1"); the trailing +1 is a
    fixed end allowance. Mirrors the spreadsheet that Kyle uses to size rails
    and attachments by hand (Calculator!E5 = B*(C+1)+1).
    """
    if panel_dimensions_in:
        length = float(panel_dimensions_in.get("length", 74.0))
        width = float(panel_dimensions_in.get("width", 41.1))
    else:
        length = 74.0
        width = 41.1
    module_dim = length if group["orientation"] == "landscape" else width
    panels_per_row = int(group["panels_per_row"])
    return panels_per_row * (module_dim + 1.0) + 1.0


def _rail_length_ft(racking_mfr: str) -> float:
    if racking_mfr not in RACKING_RAIL_LENGTH_FT:
        raise ValueError(f"unknown racking_mfr: {racking_mfr}")
    return RACKING_RAIL_LENGTH_FT[racking_mfr]


def _resolve_sku_for_category(matrix: CustomerMatrix, category: str) -> str:
    default = matrix.category_default(category)
    if default and default.get("sku"):
        return str(default["sku"])
    for row in matrix.lines:
        if row.category == category and row.primary_sku:
            return row.primary_sku
    raise ValueError(f"customer matrix {matrix.customer_id or matrix.customer!r} is missing category {category!r}")


def _line(sku: str, qty: float | int, category: str, source_formula: str, section: str) -> dict[str, Any]:
    return {
        "sku": sku,
        "qty": qty,
        "category": category,
        "source_formula": source_formula,
        "section": section,
    }


def expand_panels_section(bom: BomInput) -> list[dict[str, Any]]:
    groups = _ensure_row_groups(bom)
    total_panels = sum(_row_total_panels(group) for group in groups)
    system_watts = total_panels * float(bom.panel_wattage)
    group_terms = [f"{group['rows']} * {group['panels_per_row']}" for group in groups]
    total_expr = " + ".join(group_terms) if group_terms else "0"
    return [
        _line(
            bom.panel_sku,
            total_panels,
            "module",
            f"total_panels = sum(rows * panels_per_row) = {total_expr} = {total_panels}; system_watts = {total_panels} * {bom.panel_wattage:g} = {system_watts:g}",
            "panels",
        )
    ]


def expand_racking_section(matrix: CustomerMatrix, bom: BomInput) -> list[dict[str, Any]]:
    groups = _ensure_row_groups(bom)
    rail_length_ft = _rail_length_ft(bom.racking_mfr)
    style = RACKING_STYLE.get(bom.racking_mfr, "two_piece")
    totals: dict[str, int] = {
        "rail": 0,
        "splice": 0,
        "attachment": 0,
        "mid_clamp": 0,
        "end_clamp": 0,
        "end_cap": 0,
        "ground_lug": 0,
        "rail_bolt": 0,
        "deck_screw": 0,
        "micro_bolt": 0,
    }
    attachment_spacing_in = RACKING_ATTACHMENT_SPACING_IN.get(bom.racking_mfr, 72.0)
    details: list[str] = []
    total_panels_all = 0
    total_rows_all = 0
    for group in groups:
        row_length_in = _row_length_in(group, bom.panel_dimensions_in)
        row_length_ft = row_length_in / 12.0
        pieces_per_run = ceil(row_length_ft / rail_length_ft)
        rows = int(group["rows"])
        panels_per_row = int(group["panels_per_row"])
        # Rail count assumes installers reuse offcuts within a row pair (top+bottom rails
        # share the same fungible pool of linear feet). So rails_per_row = ceil(total
        # linear feet needed for both rails / rail piece length), NOT 2 × ceil(one rail).
        # Per Kyle 2026-05-23: this applies to all racking manufacturers (K2, IronRidge,
        # Unirac classic, Unirac NXT). Verified against K2 fixture 1063652 (5+3+8 layout).
        rails_per_row = ceil(2 * row_length_ft / rail_length_ft)
        splices_per_row = (pieces_per_run - 1) * 2
        # Attachment formula per Kyle's racking calc (Calculator!P5 = ROUNDUP((E/I)+1,0)*2):
        # attachments_per_row = ceil(row_length/spacing + 1) × 2.
        attachments_per_row = ceil(row_length_in / attachment_spacing_in + 1) * 2
        mid_clamps_per_row = (panels_per_row - 1) * 2
        end_clamps_per_row = 4
        ground_lugs_per_row = 1
        deck_screws_per_row = attachments_per_row * 4
        micro_bolts_per_row = attachments_per_row

        total_panels_all += rows * panels_per_row
        total_rows_all += rows
        totals["rail"] += rails_per_row * rows
        totals["attachment"] += attachments_per_row * rows
        totals["ground_lug"] += ground_lugs_per_row * rows
        totals["deck_screw"] += deck_screws_per_row * rows
        totals["micro_bolt"] += micro_bolts_per_row * rows

        if style == "k2_combined":
            # K2 Splice Foot is the attachment AND the splice — no separate splice line.
            # Cross Clamp Set covers BOTH mid and end positions.
            # T-bolts count tracks attachments (one per splice-foot), not rails.
            # End caps are optional per-account — only emit when the customer matrix
            # opts in via category_defaults.end_cap.enabled=true (default: off, per Kyle 2026-05-23).
            end_cap_cfg = matrix.category_default("end_cap") or {}
            if bool(end_cap_cfg.get("enabled", False)):
                totals["end_cap"] += end_clamps_per_row * rows
            totals["mid_clamp"] += (mid_clamps_per_row + end_clamps_per_row) * rows
            totals["rail_bolt"] += attachments_per_row * rows
            # K2 Multi Mount Kit attachments require K2 4000310 deck screws explicitly
            # (6 per attachment per Kyle 2026-05-23). Splice Foot XL bundles them.
            # Otherwise the default accumulated count is dropped — see post-loop reset below.
        elif style == "combo_clamp":
            # Unirac NXT-combo: combo clamp bundles mid+end like K2, but splice is still a separate SKU.
            # Stronghold Butyl attachment kit (UNIRC SHBUTYLM2-US) bundles the rail bolt
            # into the attachment SKU — so we don't emit a separate rail_bolt line.
            # Per Kyle 2026-05-23: rail bolts are included in ALL Unirac attachment SKUs.
            totals["splice"] += splices_per_row * rows
            totals["mid_clamp"] += (mid_clamps_per_row + end_clamps_per_row) * rows
        else:
            totals["splice"] += splices_per_row * rows
            totals["mid_clamp"] += mid_clamps_per_row * rows
            totals["end_clamp"] += end_clamps_per_row * rows
            # Rail bolts for Unirac (classic + NXT) are bundled into the attachment SKU.
            # IronRidge T-bolts are 1 per attachment (per Kyle 2026-05-23, BHW-TB-03-A1
            # always tracks attachment count for IronRidge XR10 jobs).
            if bom.racking_mfr.startswith("unirac_"):
                pass  # bundled
            elif bom.racking_mfr.startswith("ironridge_"):
                totals["rail_bolt"] += attachments_per_row * rows
            else:
                totals["rail_bolt"] += rails_per_row * rows

        details.append(
            f"{group['orientation']} {rows}x{panels_per_row}: row_length_in = {panels_per_row} * {74.0 if group['orientation'] == 'landscape' else 41.1:g} + ({panels_per_row} - 1) * 0.5 = {row_length_in:g}; row_length_ft = {row_length_ft:g}; pieces_per_run = ceil({row_length_ft:g} / {rail_length_ft:g}) = {pieces_per_run}; style={style}"
        )

    # Unirac NXT MLPE & GROUND LUG CLMP (e.g. UNIRC NULGMLP1-US) is a combo SKU bundling
    # the MLPE clamp AND the ground lug. Qty = 1 per panel (MLPE) + 1 per row (ground lug).
    # Replaces the standard 1/row ground_lug formula on Unirac NXT jobs.
    if bom.racking_mfr in ("unirac_nxt", "unirac_nxt_combo"):
        totals["ground_lug"] = total_panels_all + total_rows_all
        details.append(
            f"unirac_nxt combo SKU: ground_lug = panels({total_panels_all}) + rows({total_rows_all}) = {totals['ground_lug']}"
        )

    # Deck screw post-loop reset.
    # Per Kyle 2026-05-23:
    #   - IronRidge (all variants): 6 per attachment (Halo Ultra Grip + structural screws separate)
    #   - K2 Multi Mount Kit: 6 per attachment
    #   - K2 Splice Foot XL, Unirac (all), Pegasus: bundled into attachment kit, 0 emitted
    totals["deck_screw"] = 0
    if bom.racking_mfr.startswith("ironridge_"):
        totals["deck_screw"] = totals["attachment"] * 6
        details.append(f"ironridge: deck_screw = attachments({totals['attachment']}) * 6 = {totals['deck_screw']}")
    elif style == "k2_combined" and bom.k2_attachment_style == "multi_mount":
        totals["deck_screw"] = totals["attachment"] * 6
        details.append(f"k2 multi_mount: deck_screw = attachments({totals['attachment']}) * 6 = {totals['deck_screw']}")
    elif bom.racking_mfr in ("unirac_nxt", "unirac_nxt_combo"):
        # Per Kyle 2026-05-27: Unirac NXT needs deck screws as a separate line at
        # 4 per attachment (Claudia: 18 attachments -> 72 screws). Overrides the
        # earlier "Unirac bundles deck screws" assumption.
        totals["deck_screw"] = totals["attachment"] * 4
        details.append(f"unirac_nxt: deck_screw = attachments({totals['attachment']}) * 4 = {totals['deck_screw']}")

    # micro_bolt is bundled into the attachment SKU in every observed real BOM
    # (K2 Splice Foot kit ships with screws, IronRidge Halo Ultragrip ships with structural screws,
    # etc.). deck_screw is conditionally emitted: K2 Multi Mount Kit needs separate screws
    # (4000310 at 6/attachment); Splice Foot XL bundles them.
    order = ["rail", "splice", "attachment", "mid_clamp", "end_clamp", "end_cap", "ground_lug", "rail_bolt", "deck_screw"]
    out: list[dict[str, Any]] = []
    for category in order:
        if totals[category] == 0 and style == "k2_combined" and category in ("splice", "end_clamp"):
            # K2 deliberately has zero of these — skip emitting so diff shows no spurious lines
            continue
        if totals[category] == 0 and style == "combo_clamp" and category == "end_clamp":
            # Unirac NXT-combo bundles end clamp into the combo (mid_clamp) total — skip empty line
            continue
        if totals[category] == 0 and category == "end_cap":
            # End caps are account-driven (opt-in via customer matrix). When disabled
            # or for non-K2 racking, skip the empty line to keep the diff clean.
            continue
        if totals[category] == 0 and category == "rail_bolt":
            # Unirac racking bundles rail bolts into the attachment SKU (per Kyle).
            # Skip emitting an empty rail_bolt line on those builds.
            continue
        if totals[category] == 0 and category == "deck_screw":
            # Deck screws only emit on K2 multi-mount jobs (per Kyle); other attachment
            # styles bundle them. Skip the empty line everywhere else.
            continue
        out.append(
            _line(
                _resolve_sku_for_category(matrix, category),
                totals[category],
                category,
                "; ".join(details) + f"; total_{category} = {totals[category]}",
                "racking",
            )
        )
    return out


def expand_enphase_inverter_section(matrix: CustomerMatrix, bom: BomInput) -> list[dict[str, Any]]:
    groups = _ensure_row_groups(bom)
    total_panels = sum(_row_total_panels(group) for group in groups)
    # Per Kyle (2026-05-23, refined):
    #   Q-TERMs  = ceil(total_panels / 11)  -- 1 per ~11 panels (trunk terminator coverage)
    #   Q-SEALs  = 1 per gap > 1ft between adjacent panels (vent stacks, row breaks, etc.)
    #   Q-CABLEs = panel_count + Q-SEAL count
    total_rows = sum(int(group["rows"]) for group in groups)
    total_gaps = sum(int(group.get("gaps_over_1ft", 0)) for group in groups)
    q_term_caps = ceil(total_panels / 11)
    q_seal_caps = total_gaps
    q_cables = total_panels + q_seal_caps
    return [
        _line(_resolve_sku_for_category(matrix, "microinverter"), total_panels, "microinverter", f"microinverters = total_panels = {total_panels}", "inverter"),
        _line(_resolve_sku_for_category(matrix, "q_cable"), q_cables, "q_cable", f"q_cables = total_panels({total_panels}) + q_seal_caps({q_seal_caps}) = {q_cables}", "inverter"),
        _line(_resolve_sku_for_category(matrix, "q_seal_cap"), q_seal_caps, "q_seal_cap", f"q_seal_caps = sum(gaps_over_1ft per group) = {q_seal_caps}", "inverter"),
        _line(_resolve_sku_for_category(matrix, "q_term_cap"), q_term_caps, "q_term_cap", f"q_term_caps = total_rows = {q_term_caps}", "inverter"),
        _line(_resolve_sku_for_category(matrix, "combiner"), 1, "combiner", "iq_combiner_with_gateway = 1", "inverter"),
        _line(_resolve_sku_for_category(matrix, "cell_modem"), 1, "cell_modem", "cell_modem = 1 per Enphase system (blocked_skus to opt out per account)", "inverter"),
    ]


def expand_solaredge_inverter_section(matrix: CustomerMatrix, bom: BomInput) -> list[dict[str, Any]]:
    groups = _ensure_row_groups(bom)
    total_panels = sum(_row_total_panels(group) for group in groups)
    system_watts = total_panels * float(bom.panel_wattage)
    power_optimizers = total_panels
    hybrid_inverter = 1 if system_watts <= 28000 else 2
    return [
        _line(_resolve_sku_for_category(matrix, "optimizer"), power_optimizers, "optimizer", f"power_optimizers = total_panels = {total_panels}", "inverter"),
        _line(_resolve_sku_for_category(matrix, "inverter"), hybrid_inverter, "inverter", f"hybrid_inverter = (system_watts <= 28000) ? 1 : 2; system_watts = {system_watts:g} => {hybrid_inverter}", "inverter"),
        _line(_resolve_sku_for_category(matrix, "ct_225a"), 1, "ct_225a", "ct_225A = 1", "inverter"),
        _line(_resolve_sku_for_category(matrix, "cell_modem"), 1, "cell_modem", "cell_modem = 1 per SolarEdge system (blocked_skus to opt out per account)", "inverter"),
    ]


def expand_tesla_string_inverter_section(matrix: CustomerMatrix, bom: BomInput) -> list[dict[str, Any]]:
    """Tesla string inverter (e.g., Tesla 7600 / 3800 — same SKU, field-programmed).

    Per Kyle (2026-05-22): one inverter handles up to 14.2 kW DC, then add another.
    One gateway per system regardless of inverter count. MCI count = ceil(modules/3).
    """
    groups = _ensure_row_groups(bom)
    total_panels = sum(_row_total_panels(group) for group in groups)
    system_watts = total_panels * float(bom.panel_wattage)
    system_kw = system_watts / 1000.0
    inverter_count = max(1, ceil(system_kw / 14.2))
    mci_rsd = ceil(total_panels / 3)
    return [
        _line(_resolve_sku_for_category(matrix, "tesla_string_inverter"), inverter_count, "tesla_string_inverter",
              f"inverter_count = MAX(1, ROUNDUP({system_kw:g} / 14.2)) = {inverter_count}", "inverter"),
        _line(_resolve_sku_for_category(matrix, "gateway"), 1, "gateway", "gateway = 1 per system", "inverter"),
        _line(_resolve_sku_for_category(matrix, "mci_rsd"), mci_rsd, "mci_rsd",
              f"mci_rsd = ROUNDUP({total_panels} / 3) = {mci_rsd}", "inverter"),
    ]


def expand_tesla_inverter_section(matrix: CustomerMatrix, bom: BomInput) -> list[dict[str, Any]]:
    groups = _ensure_row_groups(bom)
    total_panels = sum(_row_total_panels(group) for group in groups)
    system_watts = total_panels * float(bom.panel_wattage)
    pw3_base = max(1, ceil(system_watts / 15000))
    mci_rsd = ceil(total_panels / 3)
    return [
        _line(_resolve_sku_for_category(matrix, "powerwall_3"), pw3_base, "powerwall_3", f"pw3_base = MAX(1, ROUNDUP({system_watts:g} / 15000)) = {pw3_base}", "inverter"),
        _line(_resolve_sku_for_category(matrix, "gateway"), 1, "gateway", "gateway = 1", "inverter"),
        _line(_resolve_sku_for_category(matrix, "mci_rsd"), mci_rsd, "mci_rsd", f"mci_rsd = ROUNDUP({total_panels} / 3) = {mci_rsd}", "inverter"),
    ]


def expand_enphase_storage_section(matrix: CustomerMatrix, bom: BomInput) -> list[dict[str, Any]]:
    battery_target_kwh = float(bom.battery_target_kwh)
    if battery_target_kwh <= 0:
        return []
    units_10c = ceil(battery_target_kwh / 10.0)
    battery_blocks = units_10c * 2
    battery_covers = units_10c
    meter_collar = 1
    meter_socket_jumper = 1
    return [
        _line(_resolve_sku_for_category(matrix, "storage_unit_10c"), units_10c, "storage_unit_10c", f'"10C" units = ROUNDUP({battery_target_kwh:g} / 10) = {units_10c}', "storage"),
        _line(_resolve_sku_for_category(matrix, "storage_block_5kwh"), battery_blocks, "storage_block_5kwh", f'battery_blocks_5kWh = {units_10c} * 2 = {battery_blocks}', "storage"),
        _line(_resolve_sku_for_category(matrix, "storage_cover"), battery_covers, "storage_cover", f'battery_covers = {units_10c}', "storage"),
        _line(_resolve_sku_for_category(matrix, "meter_collar"), meter_collar, "meter_collar", "meter_collar = 1", "storage"),
        _line(_resolve_sku_for_category(matrix, "meter_socket_jumper"), meter_socket_jumper, "meter_socket_jumper", "meter_socket_jumper = 1", "storage"),
    ]


def expand_solaredge_storage_section(matrix: CustomerMatrix, bom: BomInput) -> list[dict[str, Any]]:
    battery_target_kwh = float(bom.battery_target_kwh)
    if battery_target_kwh <= 0:
        return []
    battery_blocks = ceil(battery_target_kwh / 5.0)
    battery_link = 1
    meter_collar = 1
    wall_mount_bracket = ceil(battery_blocks / 2.0)
    return [
        _line(_resolve_sku_for_category(matrix, "storage_block_5kwh"), battery_blocks, "storage_block_5kwh", f"battery_blocks_5kWh = ROUNDUP({battery_target_kwh:g} / 5) = {battery_blocks}", "storage"),
        _line(_resolve_sku_for_category(matrix, "storage_link"), battery_link, "storage_link", "battery_link = 1", "storage"),
        _line(_resolve_sku_for_category(matrix, "meter_collar"), meter_collar, "meter_collar", "meter_collar = 1", "storage"),
        _line(_resolve_sku_for_category(matrix, "wall_mount_bracket"), wall_mount_bracket, "wall_mount_bracket", f"wall_mount_bracket = ROUNDUP({battery_blocks} / 2) = {wall_mount_bracket}", "storage"),
    ]


def expand_tesla_storage_section(matrix: CustomerMatrix, bom: BomInput) -> list[dict[str, Any]]:
    battery_target_kwh = float(bom.battery_target_kwh)
    if battery_target_kwh <= 0:
        return []
    groups = _ensure_row_groups(bom)
    total_panels = sum(_row_total_panels(group) for group in groups)
    system_watts = total_panels * float(bom.panel_wattage)
    pw3_base = max(1, ceil(system_watts / 15000))
    base_coverage = pw3_base * 14.0
    pw3_expansions = max(0, ceil((battery_target_kwh - base_coverage) / 13.5)) if battery_target_kwh > base_coverage else 0
    pw3_total_units = pw3_base + pw3_expansions
    # Emit as powerwall_3 (matches how BOMs categorize the actual PW3 SKU 1707000).
    # Section is "inverter" because that's where powerwall_3 lives in PHASE_1_SECTIONS
    # (it's tagged as inverter-side per the categorizer rules).
    return [
        _line(
            _resolve_sku_for_category(matrix, "powerwall_3"),
            pw3_total_units,
            "powerwall_3",
            f"pw3_units = pw3_base({pw3_base}) + expansions({pw3_expansions}) = {pw3_total_units}; "
            f"base_coverage = {pw3_base} * 14 = {base_coverage:g}; "
            f"target = {battery_target_kwh:g} kWh",
            "inverter",
        ),
    ]


def group_lines_by_section(lines: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    sections = {"panels": [], "inverter": [], "racking": [], "storage": []}
    for line in lines:
        sections.setdefault(str(line.get("section", "")), []).append(line)
    return sections


def expand_bom(bom: BomInput, matrix: CustomerMatrix | None = None) -> list[dict[str, Any]]:
    resolved_matrix = matrix or load_customer_matrix_by_slug(bom.customer_slug)
    lines: list[dict[str, Any]] = []
    lines.extend(expand_panels_section(bom))

    inverter_system = bom.inverter_system
    # Resolve the storage path. battery_brand="tesla_pw3" overrides the inverter-native
    # storage when Tesla PW3 is paired with Enphase/SolarEdge (per Kyle 2026-05-23).
    storage_path = bom.battery_brand
    if storage_path == "auto":
        storage_path = {
            "enphase": "enphase",
            "solaredge": "solaredge",
            "tesla": "tesla_pw3",
            "tesla_string": "tesla_pw3",
        }.get(inverter_system, "enphase")

    if inverter_system == "enphase":
        lines.extend(expand_enphase_inverter_section(resolved_matrix, bom))
    elif inverter_system == "solaredge":
        lines.extend(expand_solaredge_inverter_section(resolved_matrix, bom))
    elif inverter_system == "tesla":
        lines.extend(expand_tesla_inverter_section(resolved_matrix, bom))
    elif inverter_system == "tesla_string":
        lines.extend(expand_tesla_string_inverter_section(resolved_matrix, bom))
    else:
        raise ValueError(f"unsupported inverter_system: {inverter_system}")

    if storage_path == "enphase":
        lines.extend(expand_enphase_storage_section(resolved_matrix, bom))
    elif storage_path == "solaredge":
        lines.extend(expand_solaredge_storage_section(resolved_matrix, bom))
    elif storage_path == "tesla_pw3":
        if float(bom.battery_target_kwh) > 0:
            lines.extend(expand_tesla_storage_section(resolved_matrix, bom))
            # PW3 added to a non-Tesla inverter system requires the Tesla Backup Switch Kit
            # (TESLA 1624171-00-X) — 1 per install. Per Kyle 2026-05-23.
            if inverter_system in ("enphase", "solaredge"):
                lines.append(_line(
                    _resolve_sku_for_category(resolved_matrix, "backup_switch"),
                    1,
                    "backup_switch",
                    f"backup_switch = 1 (PW3 hybrid with {inverter_system} inverter)",
                    "inverter",
                ))

    lines.extend(expand_racking_section(resolved_matrix, bom))
    return lines
