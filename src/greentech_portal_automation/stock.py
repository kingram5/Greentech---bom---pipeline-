from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from xml.etree import ElementTree as ET


XLSX_NS = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


@dataclass(slots=True)
class StockSnapshot:
    path: Path
    mtime: float
    quantities: dict[str, int]

    def available(self, sku: str) -> int:
        return int(self.quantities.get(str(sku).strip(), 0))


def load_stock_snapshot(path: str | Path) -> StockSnapshot:
    path = Path(path)
    quantities = read_xlsx_stock_quantities(path)
    return StockSnapshot(path=path, mtime=path.stat().st_mtime, quantities=quantities)


class StockWatcher:
    def __init__(self, path: str | Path, loader: Callable[[Path], StockSnapshot] = load_stock_snapshot):
        self.path = Path(path)
        self.loader = loader
        self._mtime: float | None = None
        self._snapshot: StockSnapshot | None = None

    def poll(self) -> StockSnapshot | None:
        if not self.path.exists():
            return self._snapshot
        current = self.path.stat().st_mtime
        if self._snapshot is None or self._mtime is None or current > self._mtime:
            self._snapshot = self.loader(self.path)
            self._mtime = current
        return self._snapshot


def read_xlsx_stock_quantities(path: Path) -> dict[str, int]:
    with zipfile.ZipFile(path) as zf:
        shared_strings = _read_shared_strings(zf)
        sheet_xml = zf.read("xl/worksheets/sheet1.xml")
        return _extract_stock_rows(sheet_xml, shared_strings)


def _read_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    try:
        data = zf.read("xl/sharedStrings.xml")
    except KeyError:
        return []
    root = ET.fromstring(data)
    values: list[str] = []
    for si in root.findall("a:si", XLSX_NS):
        parts = []
        for t in si.iterfind(".//a:t", XLSX_NS):
            parts.append(t.text or "")
        values.append("".join(parts))
    return values


def _extract_stock_rows(sheet_xml: bytes, shared_strings: list[str]) -> dict[str, int]:
    root = ET.fromstring(sheet_xml)
    rows = root.findall(".//a:row", XLSX_NS)
    header_map: dict[str, int] = {}
    quantities: dict[str, int] = {}
    for row_index, row in enumerate(rows):
        cells = _parse_row(row, shared_strings)
        if row_index == 0:
            header_map = _infer_headers(cells)
            continue
        sku = _pick(cells, header_map, kind="sku")
        qty_text = _pick(cells, header_map, kind="qty")
        if not sku:
            continue
        quantities[sku] = quantities.get(sku, 0) + _to_int(qty_text)
    return quantities


def _parse_row(row: ET.Element, shared_strings: list[str]) -> dict[int, str]:
    result: dict[int, str] = {}
    for cell in row.findall("a:c", XLSX_NS):
        ref = cell.attrib.get("r", "A1")
        col_idx = _col_index(ref)
        value = _cell_value(cell, shared_strings)
        if value is not None:
            result[col_idx] = value.strip()
    return result


def _infer_headers(cells: dict[int, str]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for idx, value in cells.items():
        key = re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()
        if not key:
            continue
        if any(token in key for token in ("sku", "part", "item", "product")):
            mapping.setdefault("sku", idx)
        if any(token in key for token in ("qty", "quantity", "available", "on hand", "stock")):
            mapping.setdefault("qty", idx)
    return mapping


def _pick(cells: dict[int, str], header_map: dict[str, int], kind: str) -> str:
    if kind in header_map:
        return cells.get(header_map[kind], "")
    return cells.get(0 if kind == "sku" else 1, "")


def _to_int(value: str) -> int:
    if not value:
        return 0
    cleaned = re.sub(r"[^0-9-]", "", value)
    return int(cleaned or 0)


def _col_index(cell_ref: str) -> int:
    letters = re.match(r"[A-Z]+", cell_ref.upper())
    if not letters:
        return 0
    total = 0
    for ch in letters.group(0):
        total = total * 26 + (ord(ch) - 64)
    return total - 1


def _cell_value(cell: ET.Element, shared_strings: list[str]) -> str | None:
    cell_type = cell.attrib.get("t")
    value = cell.findtext("a:v", default="", namespaces=XLSX_NS)
    if cell_type == "s":
        if value == "":
            return ""
        return shared_strings[int(value)]
    if cell_type == "inlineStr":
        return cell.findtext("a:is/a:t", default="", namespaces=XLSX_NS)
    return value
