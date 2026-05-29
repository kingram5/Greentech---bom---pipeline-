from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pdfplumber


LINE_RE = re.compile(
    r"^(?P<ln>\d{2})\s+(?P<product>.+?)\s+(?P<qty>\d+)\s+\$(?P<price>[\d,.]+)\s+(?P<per>[EMC])\s+\$(?P<ext>[\d,.]+)\s*$"
)

# Greentech Renewables Dallas POS sales-order format:
#   "24 QCELL Q.PEAK DUO BLK ML-G10.C+ 410 DOM 410W 132 HC 1000V BLK/BLK 215.25 E 5166.00 T"
# Pattern: QTY  SKU+DESCRIPTION  PRICE  PER(E/M/C)  EXT_PRICE  TAX(T/N)
# Two variants observed in Greentech sales-order PDFs:
#   Dallas POS (with prices): "24 QCELL Q.PEAK ... 215.25 E 5166.00 T"
#   Tampa Bay (price-omitted): "17 K2 4000719 RAIL <>CR 44-X 172'', MILL(100) *FC T"
# Both end with a tax flag (T/N). Price columns are optional.
SALES_ORDER_LINE_RE = re.compile(
    r"^(?P<qty>\d+)\s+(?P<product>[A-Z0-9].+?)"
    r"(?:\s+(?P<price>[\d,]+\.\d{2})\s+(?P<per>[EMC])\s+(?P<ext>[\d,]+\.\d{2}))?"
    r"\s+[TN]\s*$"
)
SALES_ORDER_HEADER_RE = re.compile(r"ORDERED PRODUCT CODE DESCRIPTION", re.IGNORECASE)
# Sales-order PDFs are prefixed by a branch register code (4 digits) hyphenated with
# the quote number. Observed: 0237- for Dallas, 8018- for Tampa Bay. Match any branch.
SALES_ORDER_QUOTE_RE = re.compile(r"\b\d{4}-(?P<quote>\d{7,})\b")
SALES_ORDER_SHIP_RE = re.compile(r"SOLD TO:\s*(?P<customer>.+?)\s+THIS IS NOT", re.IGNORECASE)
SALES_ORDER_JOB_RE = re.compile(r"JOB NAME AND ADDRESS\s*SHOP ACCOUNT.*\n[^\n]*?\s+(?P<job>[A-Z][A-Z ]+?)\s+\d{2}/\d{2}/\d{2}", re.IGNORECASE)
INFO_RE = re.compile(r"^(?P<ln>\d{2})\s+(?P<text>.+?)\s*$")
QUOTE_RE = re.compile(r"Quote:\s*Q?(?P<quote>\d+)\s+Revision\s*#?:\s*(?P<rev>\d+)", re.IGNORECASE)
JOB_RE = re.compile(r"Job Name:\s*(?P<job>.+?)\s+Expires On:", re.IGNORECASE)
SHIP_RE = re.compile(r"Ship To:\s*(?P<customer>.+?)\s+Customer PO\s*#?:", re.IGNORECASE)
PO_RE = re.compile(r"Customer PO\s*#?:\s*(?P<po>\d+)", re.IGNORECASE)
TOTAL_RE = re.compile(r"Total:\s*\$?(?P<total>[\d,.]+)", re.IGNORECASE)
MERCH_RE = re.compile(r"Merchandise:\s*\$?(?P<merch>[\d,.]+)", re.IGNORECASE)


@dataclass(slots=True)
class BomLineItem:
    ln: int
    sku: str
    description: str
    qty: int
    unit_price: float
    per: str
    ext_price: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "ln": self.ln,
            "sku": self.sku,
            "description": self.description,
            "qty": self.qty,
            "unit_price": self.unit_price,
            "per": self.per,
            "ext_price": self.ext_price,
        }


@dataclass(slots=True)
class BomQuote:
    quote_number: str = ""
    revision: str = ""
    customer: str = ""
    job_name: str = ""
    customer_po: str = ""
    merchandise_total: float = 0.0
    grand_total: float = 0.0
    info_lines: list[str] = field(default_factory=list)
    line_items: list[BomLineItem] = field(default_factory=list)
    raw_text: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "quote_number": self.quote_number,
            "revision": self.revision,
            "customer": self.customer,
            "job_name": self.job_name,
            "customer_po": self.customer_po,
            "merchandise_total": self.merchandise_total,
            "grand_total": self.grand_total,
            "info_lines": self.info_lines,
            "line_items": [li.as_dict() for li in self.line_items],
        }


def _money(value: str) -> float:
    return float(value.replace(",", ""))


def _extract_pages_text(path: str | Path) -> str:
    parts: list[str] = []
    with pdfplumber.open(str(path)) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            parts.append(text)
    return "\n".join(parts)


def parse_bom_pdf(path: str | Path) -> BomQuote:
    text = _extract_pages_text(path)
    quote = BomQuote(raw_text=text)

    if m := QUOTE_RE.search(text):
        quote.quote_number = m.group("quote")
        quote.revision = m.group("rev")
    if m := JOB_RE.search(text):
        quote.job_name = m.group("job").strip()
    if m := SHIP_RE.search(text):
        quote.customer = m.group("customer").strip()
    if m := PO_RE.search(text):
        quote.customer_po = m.group("po")
    if m := MERCH_RE.search(text):
        quote.merchandise_total = _money(m.group("merch"))
    if m := TOTAL_RE.search(text):
        quote.grand_total = _money(m.group("total"))

    lines = text.splitlines()
    pending_line: BomLineItem | None = None
    description_collected: list[str] = []
    in_items_section = False

    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("LN Product"):
            in_items_section = True
            continue
        if not in_items_section:
            continue
        product_match = LINE_RE.match(line)
        if product_match:
            if pending_line is not None:
                pending_line.description = _dedupe_join(description_collected)
                quote.line_items.append(pending_line)
            ln = int(product_match.group("ln"))
            pending_line = BomLineItem(
                ln=ln,
                sku=product_match.group("product").strip(),
                description="",
                qty=int(product_match.group("qty")),
                unit_price=_money(product_match.group("price")),
                per=product_match.group("per"),
                ext_price=_money(product_match.group("ext")),
            )
            description_collected = []
            continue
        info_match = INFO_RE.match(line)
        if info_match and pending_line is None:
            text_body = info_match.group("text").strip()
            if not _is_header_token(text_body):
                quote.info_lines.append(text_body)
            continue
        if pending_line is not None and _looks_like_description(line):
            description_collected.append(line)

    if pending_line is not None:
        pending_line.description = _dedupe_join(description_collected)
        quote.line_items.append(pending_line)

    # Fallback: if the standard "Customer Quote" parse yielded no line items,
    # try the Greentech Dallas POS sales-order format (3 fixtures observed so far:
    # 1115803, 1116114, 1230224). Different layout, no "LN Product" header.
    if not quote.line_items:
        _parse_sales_order_format(text, quote)

    return quote


def _parse_sales_order_format(text: str, quote: BomQuote) -> None:
    """Parse Greentech Dallas POS sales-order PDFs (no Quote header, columnar layout)."""
    if m := SALES_ORDER_QUOTE_RE.search(text):
        quote.quote_number = m.group("quote")
    if m := SALES_ORDER_SHIP_RE.search(text):
        quote.customer = m.group("customer").strip()
    if m := SALES_ORDER_JOB_RE.search(text):
        quote.job_name = m.group("job").strip()

    in_items = False
    ln_counter = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if SALES_ORDER_HEADER_RE.search(line):
            in_items = True
            continue
        if not in_items:
            continue
        # Stop at the terms-and-conditions block
        if line.startswith("TITLE TO MERCHANDISE") or "* CONTINUED *" in line:
            in_items = False
            continue
        m = SALES_ORDER_LINE_RE.match(line)
        if not m:
            continue
        product = m.group("product").strip()
        # Split product into SKU (first 2 tokens — mfr + catalog_no) and description (rest).
        # This is a heuristic: most Greentech SKUs are "MFR CATNO" (e.g., K2 4000819-US, SOLED U650).
        # QCELL/SILFB modules have spaces in their catalog_no, but the description tokens still
        # carry enough signal (wattage, BLK/BLK, etc.) for the categorizer downstream.
        tokens = product.split()
        sku = " ".join(tokens[:2]) if len(tokens) >= 2 else product
        description = " ".join(tokens[2:]) if len(tokens) > 2 else ""
        ln_counter += 1
        price_str = m.group("price")
        ext_str = m.group("ext")
        quote.line_items.append(BomLineItem(
            ln=ln_counter,
            sku=sku,
            description=description,
            qty=int(m.group("qty")),
            unit_price=_money(price_str) if price_str else 0.0,
            per=m.group("per") or "E",
            ext_price=_money(ext_str) if ext_str else 0.0,
        ))


_HEADER_PREFIXES = (
    "Customer Quote For:",
    "KANSAS CITY",
    "Quote:",
    "GREENTECH RENEWABLES",
    "Tel:",
    "Quote Date:",
    "Updated On:",
    "Expires On:",
    "Job Name:",
    "Attn:",
    "Ship To:",
    "Customer PO",
    "FOB:",
    "Freight:",
    "LN Product Qty",
    "PLEASE NOTE",
    "TERMS AND",
    "CONVENIENCE AND",
    "PRIOR NOTICE",
    "* Per",
    "Merchandise:",
    "Tax:",
    "Total:",
)


def _is_header_token(s: str) -> bool:
    return any(s.startswith(p) for p in _HEADER_PREFIXES)


def _looks_like_description(s: str) -> bool:
    if _is_header_token(s):
        return False
    if re.match(r"^\d{2}\s+", s):
        return False
    return True


def _dedupe_join(lines: list[str]) -> str:
    seen: list[str] = []
    for line in lines:
        if line not in seen:
            seen.append(line)
    return " | ".join(seen)
