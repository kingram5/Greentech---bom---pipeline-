from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import openpyxl


DEFAULT_CATALOG_PATH = Path(r"C:\Users\kylei\Downloads\Cost Price Qty.xlsx")


@dataclass(slots=True, frozen=True)
class CatalogEntry:
    price_group: str
    mfr_code: str
    catalog_no: str
    description: str
    on_hand_qty: float
    avg_sales_3mo: float
    days_supply: float
    replacement_cost: float

    @property
    def sku_token(self) -> str:
        return f"{self.mfr_code} {self.catalog_no}".strip()


@dataclass(slots=True)
class Catalog:
    entries: list[CatalogEntry]
    by_key: dict[tuple[str, str], CatalogEntry]
    by_catalog_no: dict[str, list[CatalogEntry]]

    def find_sku(self, sku: str) -> CatalogEntry | None:
        mfr, catalog_no = _split_sku(sku)
        if mfr and catalog_no:
            entry = self.by_key.get((mfr.upper(), catalog_no.upper()))
            if entry:
                return entry
        candidates = self.by_catalog_no.get(catalog_no.upper(), []) if catalog_no else []
        if mfr:
            for c in candidates:
                if c.mfr_code.upper() == mfr.upper():
                    return c
        return candidates[0] if len(candidates) == 1 else None


def load_catalog(path: str | Path = DEFAULT_CATALOG_PATH) -> Catalog:
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return Catalog(entries=[], by_key={}, by_catalog_no={})

    entries: list[CatalogEntry] = []
    for raw in rows[1:]:
        if not raw or raw[2] is None:
            continue
        entry = CatalogEntry(
            price_group=str(raw[0] or "").strip(),
            mfr_code=str(raw[1] or "").strip(),
            catalog_no=str(raw[2] or "").strip(),
            description=str(raw[3] or "").strip(),
            on_hand_qty=float(raw[4] or 0),
            avg_sales_3mo=float(raw[5] or 0),
            days_supply=float(raw[6] or 0),
            replacement_cost=float(raw[7] or 0),
        )
        entries.append(entry)

    by_key: dict[tuple[str, str], CatalogEntry] = {}
    by_catalog_no: dict[str, list[CatalogEntry]] = {}
    for entry in entries:
        by_key[(entry.mfr_code.upper(), entry.catalog_no.upper())] = entry
        by_catalog_no.setdefault(entry.catalog_no.upper(), []).append(entry)

    return Catalog(entries=entries, by_key=by_key, by_catalog_no=by_catalog_no)


_SKU_SPLIT_RE = re.compile(r"^(?P<mfr>[A-Z0-9]+)\s+(?P<rest>\S.+)$")


def _split_sku(sku: str) -> tuple[str, str]:
    if not sku:
        return "", ""
    m = _SKU_SPLIT_RE.match(sku.strip().upper())
    if not m:
        return "", sku.strip().upper()
    return m.group("mfr"), m.group("rest")


# ---------------------------------------------------------------------------
# Categorizer — section + category from description / mfr / catalog_no
# ---------------------------------------------------------------------------

SECTION_PANELS = "panels"
SECTION_INVERTER = "inverter"
SECTION_RACKING = "racking"
SECTION_STORAGE = "storage"
SECTION_ELECTRICAL = "electrical"  # balance-of-system, ignored in phase-1 diff
SECTION_OTHER = "other"


_CATEGORY_RULES: list[tuple[str, str, str]] = [
    # (section, category, description_substring_uppercase)
    # Storage (check before inverter so Tesla PW3 categorizes correctly when it appears as storage)
    (SECTION_STORAGE, "storage_unit_10c", "B10C"),
    (SECTION_STORAGE, "storage_block_5kwh", "5KWH"),
    (SECTION_STORAGE, "storage_cover", "BATTERY COVER"),
    (SECTION_STORAGE, "storage_link", "BATTERY LINK"),
    (SECTION_STORAGE, "wall_mount_bracket", "BATTERY BRACKET"),
    (SECTION_STORAGE, "meter_collar", "METER COLLAR"),
    (SECTION_STORAGE, "meter_socket_jumper", "METER SOCKET JUMPER"),
    # Panels
    (SECTION_PANELS, "module", "BLK/BLK"),
    (SECTION_PANELS, "module", "MONO"),
    (SECTION_PANELS, "module", "HC 1000V"),
    (SECTION_PANELS, "module", "BIFACIAL"),
    # Inverter components
    # IRIDG BHW-MI is microinverter BONDING HARDWARE — must match before MICROINVERTER
    # so it doesn't get bucketed with actual microinverters. Treat as BoS for now.
    (SECTION_ELECTRICAL, "microinverter_bonding", "MICROINVERTER BONDING"),
    (SECTION_INVERTER, "microinverter", "MICROINVERTER"),
    (SECTION_INVERTER, "microinverter", "IQ8"),
    (SECTION_INVERTER, "microinverter", "IQ7"),
    (SECTION_INVERTER, "q_cable", "Q CABLE"),
    (SECTION_INVERTER, "q_cable", "Q-CABLE"),
    (SECTION_INVERTER, "q_seal_cap", "SEAL"),
    (SECTION_INVERTER, "q_term_cap", "TERMINATOR"),
    # Enphase Q-TERM-10 — description "TRMINATR CAP FOR Q CBLE ENDS"
    (SECTION_INVERTER, "q_term_cap", "TRMINATR"),
    (SECTION_INVERTER, "q_term_cap", "Q CBLE ENDS"),
    (SECTION_INVERTER, "combiner", "COMBINER"),
    (SECTION_INVERTER, "combiner", "IQ AM1"),
    (SECTION_INVERTER, "cell_modem", "CELL MODEM"),
    (SECTION_INVERTER, "cell_modem", "CELLMODEM"),
    # Enphase CELLMODEM-07-NA-05 — description "LTE CAT 4 MODEM W/5YR CELL PLAN"
    (SECTION_INVERTER, "cell_modem", "LTE CAT"),
    (SECTION_INVERTER, "cell_modem", "MODEM W"),
    (SECTION_INVERTER, "optimizer", "OPTIMIZER"),
    (SECTION_INVERTER, "optimizer", "U650"),
    (SECTION_INVERTER, "hybrid_inverter", "HYBRID INVERTER"),
    # SolarEdge new single-SKU residential inverters (e.g., SOLED USE11400H-USSKBEZ8 / "DOMESTIC
    # 11.4KW 1P SNGL SKU INVRTR"). Per Kyle 2026-05-23: this is now the default for all SolarEdge
    # orders. Categorize as the generic inverter line.
    (SECTION_INVERTER, "inverter", "SNGL SKU INVRTR"),
    (SECTION_INVERTER, "inverter", "1P SNGL SKU"),
    (SECTION_INVERTER, "ct_225a", "225A CT"),
    (SECTION_INVERTER, "ct_225a", "CT 225"),
    # PW3 accessories (expansion battery, harness, etc.) are balance-of-system per Kyle 2026-05-23.
    # These must precede the bare PW3/POWERWALL 3 rules below — otherwise "PW3 EXPANSION HARNESS"
    # would categorize as powerwall_3 because "PW3" matches.
    (SECTION_ELECTRICAL, "pw3_accessory", "PW3 EXPANSION"),
    (SECTION_ELECTRICAL, "pw3_accessory", "POWERWALL 3 EXPANSION"),
    (SECTION_ELECTRICAL, "pw3_accessory", "HARNESS 2M"),
    (SECTION_INVERTER, "powerwall_3", "PW3"),
    (SECTION_INVERTER, "powerwall_3", "POWERWALL 3"),
    # Tesla Backup Switch Kit (TESLA 1624171-00-X) — used when a Tesla PW3 is added to
    # a non-Tesla inverter system (Enphase/SolarEdge hybrid). Emit 1 per hybrid install.
    (SECTION_INVERTER, "backup_switch", "BACKUP SWITCH"),
    (SECTION_INVERTER, "tesla_string_inverter", "INVERTER W/SITE CONTROLLER"),
    (SECTION_INVERTER, "gateway", "GATEWAY"),
    (SECTION_INVERTER, "mci_rsd", "MCI/RSD"),
    (SECTION_INVERTER, "mci_rsd", "RAPID SHUTDOWN"),
    (SECTION_INVERTER, "mci_rsd", "RSD"),
    # Racking — rule ordering is load-bearing.
    # Splice/connector rules MUST precede generic "RAIL" or "CR 44-X" rules:
    # "DOMESTIC RL CNCTR CR 44-X" is a splice but also contains "CR 44-X".
    # Attachment rules MUST precede generic "SPLICE" rule: "SPLICE FOOT" is an attachment.
    (SECTION_RACKING, "attachment", "SPLICE FOOT"),
    (SECTION_RACKING, "attachment", "FLASHFOOT"),
    (SECTION_RACKING, "attachment", "STANDOFF"),
    (SECTION_RACKING, "attachment", "ROOF MOUNT"),
    (SECTION_RACKING, "attachment", "STRONGHOLD BUTYL"),
    (SECTION_RACKING, "attachment", "BUTYL ATT KIT"),
    (SECTION_RACKING, "attachment", "MULTIMOUNT"),
    (SECTION_RACKING, "attachment", "MULTI MOUNT"),
    (SECTION_RACKING, "attachment", "QUICKMOUNT"),
    (SECTION_RACKING, "attachment", "ULTRA GRIP"),
    (SECTION_RACKING, "attachment", "ULTRAGRIP"),
    (SECTION_RACKING, "splice", "RL CNCTR"),
    (SECTION_RACKING, "splice", "RAIL CONNECTOR"),
    (SECTION_RACKING, "splice", "SPLICE"),
    # IronRidge XR10 BOSS Splice Bar (XR10-BOSS-01-M1-US) — description "XR10 SPLC BAR BONDED".
    # Must match before the generic XR10 → rail rule below.
    (SECTION_RACKING, "splice", "SPLC BAR"),
    (SECTION_RACKING, "splice", "SPLC"),
    (SECTION_RACKING, "rail", "CR 44-X"),
    (SECTION_RACKING, "rail", "XR-10"),
    (SECTION_RACKING, "rail", "XR10"),
    (SECTION_RACKING, "rail", "XR-1000"),
    (SECTION_RACKING, "rail", "SOLARMOUNT"),
    (SECTION_RACKING, "rail", "NXT UMOUNT"),
    (SECTION_RACKING, "rail", "RAIL"),
    (SECTION_RACKING, "mid_clamp", "MID CLAMP"),
    (SECTION_RACKING, "mid_clamp", "MIDCLAMP"),
    (SECTION_RACKING, "mid_clamp", "CROSS CLAMP"),
    (SECTION_RACKING, "mid_clamp", "COMBO CLAMP"),
    # IronRidge UFO Universal Clamp (UFO-CL-01-B1) — "UNIVERSAL MODULE CLAMP"
    (SECTION_RACKING, "mid_clamp", "UNIVERSAL MODULE CLAMP"),
    (SECTION_RACKING, "mid_clamp", "UNIVRSAL CLMP"),
    (SECTION_RACKING, "end_clamp", "END CLAMP"),
    # End caps — covers K2 "END CAP 44-X" (4000176) and similar variants.
    (SECTION_RACKING, "end_cap", "END CAP"),
    (SECTION_RACKING, "ground_lug", "GROUND LUG"),
    # IronRidge XR-LUG-04-A1 — "GROUNDING LUG LOW PROFILE"
    (SECTION_RACKING, "ground_lug", "GROUNDING LUG"),
    (SECTION_RACKING, "rail_bolt", "T BOLT"),
    (SECTION_RACKING, "rail_bolt", "T-BOLT"),
    # Deck screws (separate-line emission per Kyle 2026-05-23):
    #   K2 Multi Mount Kit jobs: K2 4000310 (#14 hex head EPDM)
    #   IronRidge jobs: IRIDG HW-RD1430-01-M1 (HUG STRUCTURAL SCREW RD)
    # Both emit at 6 × attachment count. K2 Splice Foot XL bundles its screws.
    (SECTION_RACKING, "deck_screw", "DECK SCREW"),
    (SECTION_RACKING, "deck_screw", "LAG SCREW"),
    (SECTION_RACKING, "deck_screw", "EPDM HEX HEAD"),
    (SECTION_RACKING, "deck_screw", "HEX HEAD SCREW"),
    (SECTION_RACKING, "deck_screw", "STRUCTURAL SCREW"),
    # Micro mounting kits (K2 4000629-H-US) remain bundled into the attachment SKU per
    # the original micro_bolt rule. BOMs that list them explicitly are surfaced as MIS
    # so per-account customization can be modeled later (buffer/per-account cluster).
    (SECTION_ELECTRICAL, "micro_bolt", "MICRO BOLT"),
    (SECTION_ELECTRICAL, "micro_bolt", "MICRO MOUNTING"),
    # Electrical (balance-of-system) — Phase 1 ignores these
    (SECTION_ELECTRICAL, "ac_disconnect", "SFTY SW"),
    (SECTION_ELECTRICAL, "ac_disconnect", "DISCONNECT"),
    (SECTION_ELECTRICAL, "ac_disconnect", "NEMA 3R"),
    (SECTION_ELECTRICAL, "junction_box", "JUNCTION BOX"),
    (SECTION_ELECTRICAL, "junction_box", "JB-"),
    (SECTION_ELECTRICAL, "junction_box", "J-BOX"),
    (SECTION_ELECTRICAL, "junction_box", "PV J-BOX"),
    (SECTION_ELECTRICAL, "label_kit", "NEC"),
    (SECTION_ELECTRICAL, "label_kit", "LABEL"),
    (SECTION_ELECTRICAL, "meter_socket", "METER SOCKET"),
    (SECTION_ELECTRICAL, "fifth_terminal", "5TH TERMINAL"),
    (SECTION_ELECTRICAL, "fifth_terminal", "FIFTH TERMINAL"),
    (SECTION_ELECTRICAL, "conduit", "CONDUIT"),
    (SECTION_ELECTRICAL, "breaker", "BREAKER"),
    (SECTION_ELECTRICAL, "fuse", "FUSE"),
]


@dataclass(slots=True, frozen=True)
class Categorization:
    section: str
    category: str
    matched_rule: str  # the description substring that matched, or "default"


def categorize(description: str, mfr_code: str = "", catalog_no: str = "") -> Categorization:
    """Infer (section, category) from a SKU description and optional mfr/catalog.

    Description match is case-insensitive substring. Rules are evaluated top to
    bottom — first match wins. If nothing matches, returns SECTION_OTHER.
    """
    desc_upper = (description or "").upper()
    for section, category, needle in _CATEGORY_RULES:
        if needle in desc_upper:
            return Categorization(section=section, category=category, matched_rule=needle)
    return Categorization(section=SECTION_OTHER, category="unclassified", matched_rule="default")


def categorize_bom_line(
    sku: str,
    description: str,
    catalog: Catalog | None = None,
) -> Categorization:
    """Categorize a BOM line item. Prefers catalog description when available
    (catalog descriptions are more standardized than per-quote descriptions).
    """
    if catalog is not None:
        entry = catalog.find_sku(sku)
        if entry is not None:
            mfr, catalog_no = _split_sku(sku)
            return categorize(entry.description, mfr_code=entry.mfr_code, catalog_no=entry.catalog_no)
    mfr, catalog_no = _split_sku(sku)
    return categorize(description, mfr_code=mfr, catalog_no=catalog_no)
