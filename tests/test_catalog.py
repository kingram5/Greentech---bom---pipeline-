from __future__ import annotations

from pathlib import Path

import pytest

from greentech_portal_automation.catalog import (
    Catalog,
    SECTION_ELECTRICAL,
    SECTION_INVERTER,
    SECTION_PANELS,
    SECTION_RACKING,
    SECTION_STORAGE,
    categorize,
    categorize_bom_line,
    load_catalog,
)


CATALOG_PATH = Path(r"C:\Users\kylei\Downloads\Cost Price Qty.xlsx")


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    if not CATALOG_PATH.exists():
        pytest.skip(f"catalog not available: {CATALOG_PATH}")
    return load_catalog(CATALOG_PATH)


def test_catalog_loads_with_entries(catalog: Catalog):
    assert len(catalog.entries) >= 500  # we observed 1015
    assert ("LONGI", "LR5-54HPB-410M") in catalog.by_key
    assert ("K2", "4000300") in catalog.by_key


def test_catalog_find_sku_resolves_mfr_plus_catalog(catalog: Catalog):
    entry = catalog.find_sku("K2 4000819-US")
    assert entry is not None
    assert entry.mfr_code == "K2"
    assert entry.catalog_no == "4000819-US"
    assert "CR 44-X" in entry.description


def test_categorize_panel_module():
    cat = categorize("410W 108 HC 1000V BLK/BLK")
    assert cat.section == SECTION_PANELS
    assert cat.category == "module"


def test_categorize_microinverter():
    cat = categorize("IQ8HC-72-M-DOM-US MICROINVERTER")
    assert cat.section == SECTION_INVERTER
    assert cat.category == "microinverter"


def test_categorize_racking_rail():
    cat = categorize("DOMESTIC CR 44-X MAX 172\" - MILL")
    assert cat.section == SECTION_RACKING
    assert cat.category == "rail"


def test_categorize_attachment_splice_foot():
    cat = categorize("SPLICE FOOT XL W/ #14 SCREW KIT")
    assert cat.section == SECTION_RACKING
    assert cat.category == "attachment"


def test_categorize_cross_clamp_is_mid_clamp():
    cat = categorize("DOMESTIC CROSS CLAMP SET - DARK")
    assert cat.section == SECTION_RACKING
    assert cat.category == "mid_clamp"


def test_categorize_rsd_inverter_section():
    cat = categorize("MCI/RSD GEN 2")
    assert cat.section == SECTION_INVERTER
    assert cat.category == "mci_rsd"


def test_categorize_ac_disconnect_is_electrical():
    cat = categorize("60A 2P 240V 3R SFTY SW NONFUSED")
    assert cat.section == SECTION_ELECTRICAL
    assert cat.category == "ac_disconnect"


def test_categorize_junction_box_is_electrical():
    cat = categorize("PV JUNCTION BOX - ASPHALT SHINGLE")
    assert cat.section == SECTION_ELECTRICAL
    assert cat.category == "junction_box"


def test_categorize_label_kit_is_electrical():
    cat = categorize("2020 NEC - ANSI LABEL")
    assert cat.section == SECTION_ELECTRICAL
    assert cat.category == "label_kit"


def test_categorize_meter_socket_is_electrical():
    cat = categorize("125A METER SOCKET")
    assert cat.section == SECTION_ELECTRICAL
    assert cat.category == "meter_socket"


def test_categorize_fifth_terminal_is_electrical():
    cat = categorize("5TH TERMINAL, USE W/125A MTR CAN")
    assert cat.section == SECTION_ELECTRICAL
    assert cat.category == "fifth_terminal"


def test_categorize_tesla_string_inverter():
    cat = categorize("7.6KW INVERTER W/SITE CONTROLLER")
    assert cat.section == SECTION_INVERTER
    assert cat.category == "tesla_string_inverter"


def test_categorize_bom_line_uses_catalog_when_available(catalog: Catalog):
    # BOM SKU "K2 4000300" — catalog says "SPLICE FOOT XL W/ #14 SCREW KIT" → attachment
    cat = categorize_bom_line("K2 4000300", "splice foot xl #14 kit", catalog)
    assert cat.section == SECTION_RACKING
    assert cat.category == "attachment"
