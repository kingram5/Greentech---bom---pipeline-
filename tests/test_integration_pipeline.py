from __future__ import annotations

import json
from email.message import EmailMessage
from pathlib import Path

import greentech_portal_automation.gmail_watcher as gmail_watcher_module
from greentech_portal_automation.runtime import WatchLoopConfig, run_cycle


class _FakeIMAP:
    def __init__(self, raw_message: bytes):
        self._raw_message = raw_message

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def login(self, username, password):
        return "OK", [b"logged in"]

    def select(self, mailbox):
        return "OK", [b"1"]

    def search(self, charset, *criteria):
        return "OK", [b"1"]

    def fetch(self, uid, query):
        return "OK", [(b"1 (RFC822 {0})".replace(b"{0}", str(len(self._raw_message)).encode()), self._raw_message)]


def _write_xlsx(path: Path, rows: list[list[str | int]]) -> None:
    import zipfile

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


def test_full_pipeline_cycle(monkeypatch, tmp_path: Path):
    stock_source = tmp_path / "latest.xlsx"
    _write_xlsx(stock_source, [["sku", "qty"], ["SIL 440 QD DCA2", 2], ["HW-RD1430-01-M1", 9]])
    raw_email = EmailMessage()
    raw_email["From"] = "anyone@example.com"
    raw_email["Subject"] = "Daily stock"
    raw_email["Date"] = "Thu, 21 May 2026 10:00:00 +0000"
    raw_email.set_content("Attached")
    raw_email.add_attachment(
        stock_source.read_bytes(),
        maintype="application",
        subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename="COST PRICE QTY.xlsx",
    )
    fake_raw = raw_email.as_bytes()

    class FakeIMAP(_FakeIMAP):
        def __init__(self, host):
            super().__init__(fake_raw)

    monkeypatch.setattr(gmail_watcher_module.imaplib, "IMAP4_SSL", FakeIMAP)

    pending_po = tmp_path / "pending-po.json"
    pending_po.write_text(
        json.dumps(
            {
                "source": "email",
                "items": [
                    {"text": "Silfab 440", "category": "module", "quantity": 1, "line_index": 1, "customer_slug": "mayer-solar"},
                    {"text": "mystery inverter", "category": "enphase_dc_cables", "quantity": 1, "line_index": 2, "customer_slug": "mayer-solar"},
                ],
            }
        ),
        encoding="utf-8",
    )
    audit_dir = tmp_path / "audit"
    heartbeat = tmp_path / "heartbeat.jsonl"
    config = WatchLoopConfig(
        stock_target_path=tmp_path / "stock" / "latest.xlsx",
        audit_dir=audit_dir,
        heartbeat_log=heartbeat,
        pending_po_path=pending_po,
        bundles_path=Path(r"C:\Answer\projects\greentech-portal-automation\data\flashing-bundles.json"),
        checklists_path=Path(r"C:\Answer\projects\greentech-portal-automation\data\companion-checklists.yaml"),
        interval_seconds=15,
        gmail_host="imap.gmail.com",
        gmail_username="user@gmail.com",
        gmail_password="secret",
    )

    result = run_cycle(config)

    assert config.stock_target_path.exists()
    assert len(result.attachment_saved) == 1
    assert len(result.resolved_lines) == 2
    assert result.resolved_lines[0]["customer"] == "Mayer Solar"
    assert result.resolved_lines[0]["routing_decision"] == "QUICK_ORDER"
    assert result.resolved_lines[0]["sku_resolved"] == "SIL 440 QD DCA2"
    assert result.resolved_lines[1]["checklist_items"]
    audit_files = sorted(audit_dir.glob("*.jsonl"))
    assert len(audit_files) == 1
    assert audit_files[0].read_text(encoding="utf-8").count("\n") == 2
    assert heartbeat.exists()
    assert "watcher_heartbeat" in heartbeat.read_text(encoding="utf-8")
