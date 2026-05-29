from __future__ import annotations

import json
import zipfile
from pathlib import Path

from greentech_portal_automation.audit import append_audit_record
from greentech_portal_automation.bundles import load_flashing_bundles
from greentech_portal_automation.matrix import load_customer_matrix, load_customer_matrix_by_slug
from greentech_portal_automation.resolver import POInput, resolve_po_line
from greentech_portal_automation.stock import load_stock_snapshot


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


def _matrix(tmp_path: Path) -> Path:
    matrix = {
        "customer": "Mayer",
        "customer_id": "mayer",
        "version": "2026-05-21",
        "category_defaults": {"inverter": {"sku": "XG-5000"}},
        "blocked_skus": ["OLD-SKU-123"],
        "lines": [
            {
                "source_label": "400W Qcells",
                "primary_sku": "Q.PEAK-DUO-G11+-400",
                "aliases": ["Qcells 400W", "Q PEAK DUO G11 400"],
                "category": "module",
                "preferred_alternates": ["Q.PEAK-DUO-G11+-405"],
            },
            {
                "source_label": "Unirac flashing",
                "primary_sku": "004BUTYLM-US",
                "aliases": ["Unirac 004BUTYLM-US"],
                "category": "flashing",
            },
        ],
    }
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(matrix), encoding="utf-8")
    return path


def test_exact_match_triggers_quick_order_and_hard_bundle(tmp_path: Path):
    matrix = load_customer_matrix(_matrix(tmp_path))
    xlsx = tmp_path / "stock.xlsx"
    _write_xlsx(xlsx, [["sku", "qty"], ["004BUTYLM-US", 3], ["HW-RD1430-01-M1", 12]])
    stock = load_stock_snapshot(xlsx)
    bundles = load_flashing_bundles(Path("C:/Answer/projects/greentech-portal-automation/data/flashing-bundles.json"))
    result = resolve_po_line(
        matrix,
        POInput(text="004BUTYLM-US", category="flashing", quantity=1, line_index=2),
        stock=stock,
        flashing_bundles=bundles,
    )
    assert result.resolution_layer == 1
    assert result.routing_decision == "QUICK_ORDER"
    assert result.hard_bundle is not None
    assert result.hard_bundle.child_sku == "HW-RD1430-01-M1"
    assert result.hard_bundle.total_qty == 4


def test_alias_match_triggers_quick_order(tmp_path: Path):
    matrix = load_customer_matrix(_matrix(tmp_path))
    result = resolve_po_line(
        matrix,
        POInput(text="400W Qcells", category="module", quantity=1, line_index=1),
        stock=None,
        flashing_bundles=None,
    )
    assert result.resolution_layer == 2
    assert result.routing_decision == "QUICK_ORDER"
    assert result.sku_resolved == "Q.PEAK-DUO-G11+-400"
    assert "alias_match" in result.flags


def test_missing_category_default_routes_to_request_quote(tmp_path: Path):
    matrix = load_customer_matrix(_matrix(tmp_path))
    result = resolve_po_line(
        matrix,
        POInput(text="mystery inverter", category="battery", quantity=1, line_index=4),
        stock=None,
        flashing_bundles=None,
    )
    assert result.routing_decision == "REQUEST_A_QUOTE"
    assert result.resolution_layer == 5
    assert "no_category_default" in result.flags


def test_layer_four_uses_global_stock_without_matrix_entry(tmp_path: Path):
    matrix = load_customer_matrix(_matrix(tmp_path))
    xlsx = tmp_path / "stock.xlsx"
    _write_xlsx(xlsx, [["sku", "qty"], ["GLOBAL-SKU-9", 8]])
    stock = load_stock_snapshot(xlsx)
    result = resolve_po_line(
        matrix,
        POInput(text="GLOBAL-SKU-9", category="inverter", quantity=1, line_index=6),
        stock=stock,
        flashing_bundles=None,
    )
    assert result.resolution_layer == 4
    assert result.confidence == 0.5
    assert result.routing_decision == "PARK_FOR_HUMAN"
    assert "no_matrix_entry" in result.flags


def test_stock_out_parks_even_on_exact_match(tmp_path: Path):
    matrix = load_customer_matrix(_matrix(tmp_path))
    xlsx = tmp_path / "stock.xlsx"
    _write_xlsx(xlsx, [["sku", "qty"], ["Q.PEAK-DUO-G11+-400", 0]])
    stock = load_stock_snapshot(xlsx)
    result = resolve_po_line(
        matrix,
        POInput(text="Q.PEAK-DUO-G11+-400", category="module", quantity=1, line_index=7),
        stock=stock,
        flashing_bundles=None,
    )
    assert result.routing_decision == "PARK_FOR_HUMAN"
    assert "stock_out" in result.flags
    assert result.stock_qty == 0


def test_load_customer_matrix_by_slug_reads_project_matrices():
    matrix = load_customer_matrix_by_slug("mayer-solar")
    assert matrix.customer == "Mayer Solar"
    assert matrix.customer_id == "mayer-solar"
    assert any(row.primary_sku == "SIL 440 QD DCA2" for row in matrix.lines)


def test_audit_appends_monthly_jsonl(tmp_path: Path):
    out = append_audit_record(
        tmp_path / "audit",
        {
            "timestamp": "2026-05-21T10:41:00Z",
            "customer": "Mayer",
            "po_source": "test",
            "line_index": 1,
            "resolution_layer": 1,
            "confidence": 1.0,
            "sku_resolved": "ABC",
            "alternates_considered": [],
            "reasoning": "ok",
            "routing_decision": "QUICK_ORDER",
            "flags": [],
        },
    )
    assert out.name == "2026-05.jsonl"
    text = out.read_text(encoding="utf-8").strip()
    assert '"routing_decision": "QUICK_ORDER"' in text
