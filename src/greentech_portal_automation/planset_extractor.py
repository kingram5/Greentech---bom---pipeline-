"""Pull design-specified fields out of a planset PDF: panel SKU + wattage,
text-listed module total, inverter system family.

Layout (row groups) is NOT taken from text — Kyle's rule: drawings only for
layout (text often lists totals which don't match per-row counts). That part is
handled by the CV detector. This module focuses on the fields text gets right.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pdfplumber


@dataclass(slots=True)
class PlansetSpecs:
    panel_sku: str | None
    panel_wattage: int | None
    panel_total_count: int | None   # text-listed total — used as confidence gate
    inverter_system: str | None      # "enphase" | "solaredge" | "tesla_string" | ...
    inverter_model: str | None
    raw_text_chars: int               # quick health check for scanned PDFs


# Module SKU patterns Kyle's batch surfaces. Capture the model number + wattage.
_PANEL_PATTERNS = [
    (r"\bJINKO\s+SOLAR[:\s]+(?P<sku>JKM[\w-]+)\s+(?P<watt>\d{3,4})\s*W", "jinko"),
    (r"\bJA\s+SOLAR[:\s]+(?P<sku>JAM\w+/[\w]+)", "ja"),
    # Longi — accept multi-dash SKUs like LR5-54HPB-405M, then optional wattage.
    (r"\bLONGI\s+SOLAR[:\s]+(?P<sku>LR\d+-\d+\w+(?:-\w+){0,2})(?:\s+(?P<watt>\d{3,4}))?", "longi"),
    (r"\bQCELL[S]?[:\s].{0,80}?Q\.PEAK\s+\S+\s+(?P<watt>\d{3,4})", "qcell"),
    # Mission Solar (also seen as "MISSION SOLAR ENERGY:").
    (r"\bMISSION\s+SOLAR(?:\s+ENERGY)?[:\s]+(?P<sku>MSE\w+)", "mission"),
    # AMPS Solar — Martha Castro planset format: "(23) AMPS SOLAR (AMPS-410P-54BB)"
    (r"\bAMPS\s+SOLAR\b.{0,40}?(?P<sku>AMPS-\d{3,4}[A-Z]-\w+)", "amps"),
    # Generic AMPS SKU fallback when text wraps weirdly across line breaks.
    (r"\b(?P<sku>AMPS-\d{3,4}P-\d+BB)\b", "amps"),
]

# Standalone wattage pattern as fallback.
_WATT_RE = re.compile(r"\b(\d{3,4})\s*W\b")

# Total panel count detection — tiered, most reliable first.
# Tier 1: "(N) <MFR> SOLAR" — appears in system-size/project-info boxes (most reliable).
_TOTAL_PAREN_RE = re.compile(
    r"\((\d{1,3})\)\s+(?:AMPS|JINKO|JA|LONGI|QCELL|QCELLS|MISSION|LR\b)\s+SOLAR",
    re.IGNORECASE,
)
# Tier 2: Sum of "STRING N: X MODULES" — common in multi-MPPT/microinverter plansets.
_STRING_RE = re.compile(r"STRING\s+\d+\s*:\s*(\d{1,3})\s+MODULES?", re.IGNORECASE)
# Tier 3 fallback: First "XX MODULES" hit (legacy, often wrong for split strings).
_TOTAL_RE = re.compile(r"\b(\d{1,3})\s+MODULES?(?:[-\s]ROOF\s+MOUNTED)?", re.IGNORECASE)

# Inverter family signals.
_INVERTER_PATTERNS = [
    ("enphase", r"\bENPHASE[:\s].{0,60}(IQ8|IQ7|IQ\s)"),
    ("solaredge", r"\bSOLAREDGE\b"),
    ("tesla_string", r"\bTESLA[:\s].{0,30}(1538000|INVERTER\s+7600)"),
    # Duracell microinverters — Dawn-to-Dusk planset format: "(11) DURACELL D600-M2A"
    ("duracell", r"\bDURACELL\s+D\d{3,4}-M\d"),
]
_INVERTER_MODEL_RE = re.compile(
    r"\b(?P<model>(?:ENPHASE|SOLAREDGE|TESLA|DURACELL)[:\s][\w\d.-]+(?:-\w+){0,3})", re.IGNORECASE
)


def extract_specs(pdf_path: str | Path, max_pages: int = 10) -> PlansetSpecs:
    """Read cover/scope pages and pull module + inverter specs out of the text."""
    text = ""
    try:
        with pdfplumber.open(str(pdf_path)) as pdf:
            for i in range(min(max_pages, len(pdf.pages))):
                page_text = pdf.pages[i].extract_text() or ""
                text += page_text + "\n"
    except Exception:
        return PlansetSpecs(None, None, None, None, None, 0)

    upper = text.upper()
    panel_sku: str | None = None
    panel_wattage: int | None = None

    for pattern, _label in _PANEL_PATTERNS:
        m = re.search(pattern, upper)
        if m:
            try:
                panel_sku = m.group("sku")
            except IndexError:
                panel_sku = None
            try:
                panel_wattage = int(m.group("watt"))
            except (IndexError, ValueError):
                pass
            break

    # SKU-embedded wattage fallback — many panel SKUs include wattage in the
    # model number (e.g. MSE385SX5R → 385W, AMPS-410P-54BB → 410W).
    if panel_wattage is None and panel_sku:
        sku_watt = re.search(r"(?:MSE|AMPS-|JKM|JAM|LR)\D*(\d{3,4})", panel_sku.upper())
        if sku_watt:
            try:
                panel_wattage = int(sku_watt.group(1))
            except ValueError:
                pass

    if panel_wattage is None:
        watt_match = _WATT_RE.search(upper)
        if watt_match:
            try:
                panel_wattage = int(watt_match.group(1))
            except ValueError:
                pass

    # Tier 1: parenthesized count near manufacturer name (most reliable).
    panel_total: int | None = None
    paren_match = _TOTAL_PAREN_RE.search(upper)
    if paren_match:
        panel_total = int(paren_match.group(1))
    # Tier 2: sum of "STRING N: X MODULES" if Tier 1 missed.
    if panel_total is None:
        strings = [int(m) for m in _STRING_RE.findall(upper)]
        if strings:
            panel_total = sum(strings)
    # Tier 3: legacy fallback (first "X MODULES" — often grabs string-1 count).
    if panel_total is None:
        total_match = _TOTAL_RE.search(upper)
        panel_total = int(total_match.group(1)) if total_match else None

    inverter_system: str | None = None
    for system, pattern in _INVERTER_PATTERNS:
        if re.search(pattern, upper):
            inverter_system = system
            break

    inv_model_match = _INVERTER_MODEL_RE.search(upper)
    inverter_model = inv_model_match.group("model") if inv_model_match else None

    return PlansetSpecs(
        panel_sku=panel_sku,
        panel_wattage=panel_wattage,
        panel_total_count=panel_total,
        inverter_system=inverter_system,
        inverter_model=inverter_model,
        raw_text_chars=len(text),
    )
