from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from greentech_portal_automation.bom import (
    BomInput,
    expand_bom,
    expand_enphase_inverter_section,
    expand_panels_section,
    expand_racking_section,
    expand_solaredge_inverter_section,
    expand_tesla_inverter_section,
    expand_tesla_storage_section,
    group_lines_by_section,
)
from greentech_portal_automation.matrix import load_customer_matrix, load_customer_matrix_by_slug


def _write_xlsx(path: Path, rows: list[list[str | int]]) -> None:
    sheet_rows = []
    for row_num, row in enumerate(rows, start=1):
        cells = []
        for col_num, value in enumerate(row, start=1):
            col = chr(64 + col_num)
            ref = f"{col}{row_num}"
            if isinstance(value, int):
                cells.append(f'<c r="{ref}"><v>{value}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{value}</t></is></c>')
        sheet_rows.append(f'<row r="{row_num}">{"".join(cells)}</row>')

    sheet_xml = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <sheetData>{''.join(sheet_rows)}</sheetData>
</worksheet>'''

    content_types = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>'''

    rels = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>'''

    workbook = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets>
</workbook>'''

    workbook_rels = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
</Relationships>'''

    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)


def _bom_matrix(tmp_path: Path) -> Path:
    matrix = {
        "customer": "Test Customer",
        "customer_id": "test-customer",
        "version": "2026-05-22",
        "category_defaults": {
            "module": {"sku": "MODULE-SKU"},
            "microinverter": {"sku": "IQ8HC-72-M-DOM-US"},
            "q_cable": {"sku": "Q-12-20-200"},
            "q_seal_cap": {"sku": "Q-SEAL-10"},
            "q_term_cap": {"sku": "Q-TERM-10"},
            "combiner": {"sku": "X-IQ-AM1-240-6C-3BRK"},
            "cell_modem": {"sku": "CELLMODEM-07-NA-05-PRO"},
            "rail": {"sku": "RAIL-SKU"},
            "splice": {"sku": "SPLICE-SKU"},
            "attachment": {"sku": "ATTACHMENT-SKU"},
            "mid_clamp": {"sku": "MID-CLAMP-SKU"},
            "end_clamp": {"sku": "END-CLAMP-SKU"},
            "ground_lug": {"sku": "GROUND-LUG-SKU"},
            "rail_bolt": {"sku": "RAIL-BOLT-SKU"},
            "deck_screw": {"sku": "DECK-SCREW-SKU"},
            "micro_bolt": {"sku": "MICRO-BOLT-SKU"},
            "optimizer": {"sku": "U650"},
            "inverter": {"sku": "USE11400H-USSKBEZ8"},
            "ct_225a": {"sku": "BI-EUSGN-03"},
            "powerwall_3": {"sku": "1707000-21-Y"},
            "gateway": {"sku": "1841000-01-Y"},
            "mci_rsd": {"sku": "1879359-15-X"},
            "storage_unit_10c": {"sku": "B10C-NC-0708-O-DOM"},
            "storage_block_5kwh": {"sku": "B05-C01-US00-1-3-DOM"},
            "storage_cover": {"sku": "B10C-COVER"},
            "meter_collar": {"sku": "MC-200-011-V01"},
            "meter_socket_jumper": {"sku": "MC-JUMPER"},
            "storage_link": {"sku": "SE-LINK"},
            "wall_mount_bracket": {"sku": "SE-BRACKET"},
            "storage_capacity": {"sku": "PW3-CAPACITY"},
        },
        "blocked_skus": [],
        "lines": [
            {"source_label": "module", "primary_sku": "MODULE-SKU", "aliases": ["module"], "category": "module", "preferred_alternates": []},
            {"source_label": "microinverter", "primary_sku": "IQ8HC-72-M-DOM-US", "aliases": ["microinverter"], "category": "microinverter", "preferred_alternates": []},
            {"source_label": "q_cable", "primary_sku": "Q-12-20-200", "aliases": ["q_cable"], "category": "q_cable", "preferred_alternates": []},
            {"source_label": "q_seal_cap", "primary_sku": "Q-SEAL-10", "aliases": ["q_seal_cap"], "category": "q_seal_cap", "preferred_alternates": []},
            {"source_label": "q_term_cap", "primary_sku": "Q-TERM-10", "aliases": ["q_term_cap"], "category": "q_term_cap", "preferred_alternates": []},
            {"source_label": "combiner", "primary_sku": "X-IQ-AM1-240-6C-3BRK", "aliases": ["combiner"], "category": "combiner", "preferred_alternates": []},
            {"source_label": "cell_modem", "primary_sku": "CELLMODEM-07-NA-05-PRO", "aliases": ["cell_modem"], "category": "cell_modem", "preferred_alternates": []},
            {"source_label": "rail", "primary_sku": "RAIL-SKU", "aliases": ["rail"], "category": "rail", "preferred_alternates": []},
            {"source_label": "splice", "primary_sku": "SPLICE-SKU", "aliases": ["splice"], "category": "splice", "preferred_alternates": []},
            {"source_label": "attachment", "primary_sku": "ATTACHMENT-SKU", "aliases": ["attachment"], "category": "attachment", "preferred_alternates": []},
            {"source_label": "mid_clamp", "primary_sku": "MID-CLAMP-SKU", "aliases": ["mid_clamp"], "category": "mid_clamp", "preferred_alternates": []},
            {"source_label": "end_clamp", "primary_sku": "END-CLAMP-SKU", "aliases": ["end_clamp"], "category": "end_clamp", "preferred_alternates": []},
            {"source_label": "ground_lug", "primary_sku": "GROUND-LUG-SKU", "aliases": ["ground_lug"], "category": "ground_lug", "preferred_alternates": []},
            {"source_label": "rail_bolt", "primary_sku": "RAIL-BOLT-SKU", "aliases": ["rail_bolt"], "category": "rail_bolt", "preferred_alternates": []},
            {"source_label": "deck_screw", "primary_sku": "DECK-SCREW-SKU", "aliases": ["deck_screw"], "category": "deck_screw", "preferred_alternates": []},
            {"source_label": "micro_bolt", "primary_sku": "MICRO-BOLT-SKU", "aliases": ["micro_bolt"], "category": "micro_bolt", "preferred_alternates": []},
            {"source_label": "optimizer", "primary_sku": "U650", "aliases": ["optimizer"], "category": "optimizer", "preferred_alternates": []},
            {"source_label": "inverter", "primary_sku": "USE11400H-USSKBEZ8", "aliases": ["inverter"], "category": "inverter", "preferred_alternates": []},
            {"source_label": "ct_225a", "primary_sku": "BI-EUSGN-03", "aliases": ["ct_225a"], "category": "ct_225a", "preferred_alternates": []},
            {"source_label": "powerwall_3", "primary_sku": "1707000-21-Y", "aliases": ["powerwall_3"], "category": "powerwall_3", "preferred_alternates": []},
            {"source_label": "gateway", "primary_sku": "1841000-01-Y", "aliases": ["gateway"], "category": "gateway", "preferred_alternates": []},
            {"source_label": "mci_rsd", "primary_sku": "1879359-15-X", "aliases": ["mci_rsd"], "category": "mci_rsd", "preferred_alternates": []},
            {"source_label": "storage_unit_10c", "primary_sku": "B10C-NC-0708-O-DOM", "aliases": ["storage_unit_10c"], "category": "storage_unit_10c", "preferred_alternates": []},
            {"source_label": "storage_block_5kwh", "primary_sku": "B05-C01-US00-1-3-DOM", "aliases": ["storage_block_5kwh"], "category": "storage_block_5kwh", "preferred_alternates": []},
            {"source_label": "storage_cover", "primary_sku": "B10C-COVER", "aliases": ["storage_cover"], "category": "storage_cover", "preferred_alternates": []},
            {"source_label": "meter_collar", "primary_sku": "MC-200-011-V01", "aliases": ["meter_collar"], "category": "meter_collar", "preferred_alternates": []},
            {"source_label": "meter_socket_jumper", "primary_sku": "MC-JUMPER", "aliases": ["meter_socket_jumper"], "category": "meter_socket_jumper", "preferred_alternates": []},
            {"source_label": "storage_link", "primary_sku": "SE-LINK", "aliases": ["storage_link"], "category": "storage_link", "preferred_alternates": []},
            {"source_label": "wall_mount_bracket", "primary_sku": "SE-BRACKET", "aliases": ["wall_mount_bracket"], "category": "wall_mount_bracket", "preferred_alternates": []},
            {"source_label": "storage_capacity", "primary_sku": "PW3-CAPACITY", "aliases": ["storage_capacity"], "category": "storage_capacity", "preferred_alternates": []},
        ],
    }
    path = tmp_path / "bom-matrix.json"
    path.write_text(json.dumps(matrix), encoding="utf-8")
    return path


def test_panels_section_counts_total_panels_and_watts():
    bom = BomInput(
        customer_slug="mayer-solar",
        panel_sku="SIL 440 QD DCA2",
        panel_wattage=440,
        row_groups=[{"orientation": "portrait", "rows": 4, "panels_per_row": 10}],
        inverter_system="enphase",
        racking_mfr="ironridge_xr10",
        battery_target_kwh=0,
    )
    lines = expand_panels_section(bom)
    assert lines == [
        {
            "sku": "SIL 440 QD DCA2",
            "qty": 40,
            "category": "module",
            "source_formula": "total_panels = sum(rows * panels_per_row) = 4 * 10 = 40; system_watts = 40 * 440 = 17600",
            "section": "panels",
        }
    ]


def test_racking_section_ironridge_worked_example(tmp_path: Path):
    matrix = load_customer_matrix(_bom_matrix(tmp_path))
    bom = BomInput(
        customer_slug="mayer-solar",
        panel_sku="SIL 440 QD DCA2",
        panel_wattage=440,
        row_groups=[{"orientation": "portrait", "rows": 4, "panels_per_row": 10}],
        inverter_system="enphase",
        racking_mfr="ironridge_xr10",
        battery_target_kwh=0,
    )
    lines = expand_racking_section(matrix, bom)
    lookup = {line["category"]: line for line in lines}
    # Per Kyle's racking calc: row_length = panels × (dim+1) + 1 = 10 × 42.1 + 1 = 422".
    # Rails per row (offcut reuse) = ceil(2 × 422/12 / 14) = ceil(5.024) = 6. 4 rows × 6 = 24.
    assert lookup["rail"]["qty"] == 24
    assert lookup["splice"]["qty"] == 16
    assert lookup["attachment"]["qty"] == 56
    assert lookup["mid_clamp"]["qty"] == 72
    assert lookup["end_clamp"]["qty"] == 16
    assert lookup["ground_lug"]["qty"] == 4
    # IronRidge T-bolts: 1 per attachment (per Kyle 2026-05-23). 4 rows × 14 attachments/row = 56.
    assert lookup["rail_bolt"]["qty"] == 56
    # IronRidge deck screws: 6 per attachment (per Kyle 2026-05-23). 56 × 6 = 336.
    assert lookup["deck_screw"]["qty"] == 336
    assert "micro_bolt" not in lookup  # bundled into attachment SKU per real-BOM convention


def test_enphase_inverter_section_counts_buffers_and_gateway(tmp_path: Path):
    matrix = load_customer_matrix(_bom_matrix(tmp_path))
    bom = BomInput(
        customer_slug="mayer-solar",
        panel_sku="SIL 440 QD DCA2",
        panel_wattage=440,
        # 2 rows of 11 panels, with 2 gaps > 1ft total (e.g., one vent stack per row)
        row_groups=[{"orientation": "landscape", "rows": 2, "panels_per_row": 11, "gaps_over_1ft": 2}],
        inverter_system="enphase",
        racking_mfr="unirac_nxt",
        battery_target_kwh=0,
    )
    lines = expand_enphase_inverter_section(matrix, bom)
    lookup = {line["category"]: line for line in lines}
    assert lookup["microinverter"]["qty"] == 22
    # Q-TERM = 1 per row → 2 rows = 2
    assert lookup["q_term_cap"]["qty"] == 2
    # Q-SEAL = 1 per gap > 1ft → 2 gaps = 2
    assert lookup["q_seal_cap"]["qty"] == 2
    # Q-CABLE = panels + q_seal → 22 + 2 = 24
    assert lookup["q_cable"]["qty"] == 24
    assert lookup["combiner"]["qty"] == 1
    assert lookup["cell_modem"]["qty"] == 1


def test_enphase_inverter_section_no_gaps_default(tmp_path: Path):
    """When gaps_over_1ft is omitted, default 0 → q_seal=0, q_cable=panels."""
    matrix = load_customer_matrix(_bom_matrix(tmp_path))
    bom = BomInput(
        customer_slug="mayer-solar",
        panel_sku="SIL 440 QD DCA2",
        panel_wattage=440,
        row_groups=[{"orientation": "landscape", "rows": 3, "panels_per_row": 8}],
        inverter_system="enphase",
        racking_mfr="unirac_nxt",
        battery_target_kwh=0,
    )
    lines = expand_enphase_inverter_section(matrix, bom)
    lookup = {line["category"]: line for line in lines}
    assert lookup["microinverter"]["qty"] == 24
    assert lookup["q_term_cap"]["qty"] == 3  # 3 rows
    assert lookup["q_seal_cap"]["qty"] == 0  # no gaps declared
    assert lookup["q_cable"]["qty"] == 24  # panels + 0 seals


def test_solaredge_inverter_section_counts_and_threshold(tmp_path: Path):
    matrix = load_customer_matrix(_bom_matrix(tmp_path))
    bom = BomInput(
        customer_slug="nxt-level",
        panel_sku="SIL 440 QD DCA2",
        panel_wattage=400,
        row_groups=[{"orientation": "landscape", "rows": 1, "panels_per_row": 70}],
        inverter_system="solaredge",
        racking_mfr="unirac_nxt",
        battery_target_kwh=0,
    )
    lines = expand_solaredge_inverter_section(matrix, bom)
    lookup = {line["category"]: line for line in lines}
    assert lookup["optimizer"]["qty"] == 70
    assert lookup["inverter"]["qty"] == 1
    assert lookup["ct_225a"]["qty"] == 1
    assert lookup["cell_modem"]["qty"] == 1


def test_tesla_inverter_and_storage_worked_example(tmp_path: Path):
    matrix = load_customer_matrix(_bom_matrix(tmp_path))
    bom = BomInput(
        customer_slug="gamma-strategies",
        panel_sku="LR5-54HPB-410M",
        panel_wattage=500,
        row_groups=[{"orientation": "landscape", "rows": 1, "panels_per_row": 20}],
        inverter_system="tesla",
        racking_mfr="unirac_nxt",
        battery_target_kwh=10,
    )
    inverter_lines = expand_tesla_inverter_section(matrix, bom)
    storage_lines = expand_tesla_storage_section(matrix, bom)
    assert any(line["category"] == "powerwall_3" and line["qty"] == 1 for line in inverter_lines)
    assert any(line["category"] == "gateway" and line["qty"] == 1 for line in inverter_lines)
    assert any(line["category"] == "mci_rsd" and line["qty"] == 7 for line in inverter_lines)
    # Tesla storage now emits powerwall_3 count (matches BOM categorization), not a kWh value.
    # 10 kWh target with one 14 kWh base PW3 = 1 unit total.
    assert any(line["category"] == "powerwall_3" and line["qty"] == 1 for line in storage_lines)


def test_expand_bom_groups_all_sections_for_mayer_propel_no_battery():
    bom = BomInput(
        customer_slug="mayer-solar",
        panel_sku="SIL 440 QD DCA2",
        panel_wattage=440,
        row_groups=[{"orientation": "landscape", "rows": 2, "panels_per_row": 11}],
        inverter_system="enphase",
        racking_mfr="unirac_nxt",
        battery_target_kwh=0,
    )
    lines = expand_bom(bom)
    sections = group_lines_by_section(lines)
    assert set(sections) == {"panels", "inverter", "racking", "storage"}
    assert len(sections["panels"]) == 1
    assert sections["storage"] == []
    assert any(line["category"] == "microinverter" for line in sections["inverter"])
    assert any(line["category"] == "rail" for line in sections["racking"])
