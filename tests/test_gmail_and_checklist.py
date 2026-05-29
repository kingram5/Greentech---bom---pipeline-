from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path

from greentech_portal_automation.checklist import load_companion_checklists
from greentech_portal_automation.gmail_watcher import iter_xlsx_attachments


def test_xlsx_attachment_extraction():
    msg = EmailMessage()
    msg["Subject"] = "Daily stock"
    msg.set_content("Attached")
    msg.add_attachment(
        b"fake-xlsx-bytes",
        maintype="application",
        subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename="COST PRICE QTY.xlsx",
    )
    attachments = list(iter_xlsx_attachments(msg))
    assert len(attachments) == 1
    assert attachments[0].filename == "COST PRICE QTY.xlsx"
    assert attachments[0].content == b"fake-xlsx-bytes"


def test_checklist_loader(tmp_path: Path):
    path = tmp_path / "checklists.yaml"
    path.write_text(
        """
        enphase_dc_cables:
          items:
            - A
            - B
        """,
        encoding="utf-8",
    )
    checklists = load_companion_checklists(path)
    assert checklists.items_for("enphase_dc_cables") == ["A", "B"]
