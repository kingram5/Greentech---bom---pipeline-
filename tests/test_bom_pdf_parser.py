from __future__ import annotations

from pathlib import Path

import pytest

from greentech_portal_automation.bom_pdf_parser import parse_bom_pdf


FIXTURES_DIR = Path(r"C:\Users\kylei\Box\000 - DFW Customers\Kyle Ingram\Plansets and BOMs")


@pytest.fixture(scope="module")
def quote_1063652():
    path = FIXTURES_DIR / "1063652.pdf"
    if not path.exists():
        pytest.skip(f"fixture not available: {path}")
    return parse_bom_pdf(path)


def test_quote_metadata_parsed(quote_1063652):
    assert quote_1063652.quote_number == "1063652"
    assert quote_1063652.revision == "002"
    assert quote_1063652.customer.startswith("LUMINATE ENERGY")
    assert quote_1063652.job_name == "Malik Puryear"
    assert quote_1063652.customer_po == "737207"
    assert quote_1063652.merchandise_total == pytest.approx(5749.12)
    assert quote_1063652.grand_total == pytest.approx(6157.31)


def test_line_items_extracted_with_quantities(quote_1063652):
    items = {li.sku: li for li in quote_1063652.line_items}
    assert "LONGI LR5-54HPB-410M" in items
    assert items["LONGI LR5-54HPB-410M"].qty == 16
    assert items["TESLA 1538000-45-X"].qty == 1
    assert items["TESLA 1879359-00-X"].qty == 6  # MCI/RSD = ceil(16/3) = 6
    assert items["K2 4000819-US"].qty == 10  # rail
    assert items["K2 4000300"].qty == 38  # splice foot (attachment)
    assert items["SQD DU222RBUP"].qty == 1  # AC disconnect


def test_info_lines_capture_loan_and_installer(quote_1063652):
    info = " | ".join(quote_1063652.info_lines)
    assert "Loan Id is 737207" in info
    assert "Financed by Concert" in info
    assert "Installer is Luminate Energy LLC" in info
    assert "OSAGE AVE" not in info


def test_no_leaked_header_text_in_descriptions(quote_1063652):
    for li in quote_1063652.line_items:
        assert "PLEASE NOTE" not in li.description
        assert "Customer Quote For" not in li.description
        assert "LN Product" not in li.description
