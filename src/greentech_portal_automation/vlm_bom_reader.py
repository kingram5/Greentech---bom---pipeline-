"""Read the planset's Bill of Materials page via Claude vision.

Every residential planset has a structured BOM page (often labeled "PV-1.1" or
"BILL OF MATERIALS") listing components with quantity, description, and the
engineer-specified SKU. Reading it directly gives us a richer base BOM than
re-deriving everything from formulas — and crucially, it gives us the engineer-
specified inverter family / storage system / accessory counts we'd otherwise
have to guess.

This module owns:
  1. Pass A — locate the BOM page (similar to vlm_layout's locate pass)
  2. Pass B — read each line item: qty, description, sku, category guess

The output feeds the accessory-derivation rules + customer-matrix swap layer
in planset_pipeline.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from anthropic import Anthropic

from .vlm_layout import (
    DEFAULT_PAGE_RANGE,
    RENDER_SCALE_COUNT,
    RENDER_SCALE_LOCATE,
    VLM_MODEL,
    _call_vlm,
    _encode_image,
    _parse_json,
    _render_pages,
    _render_single_page,
)


@dataclass(slots=True)
class BomLine:
    qty: int
    description: str
    sku: str                 # planset-specified SKU (may be "N/A")
    category: str            # our normalized category (module, microinverter, ...)
    raw_equipment: str = ""  # the equipment column verbatim, for debugging


@dataclass(slots=True)
class BomReaderResult:
    ok: bool
    bom_page: int | None = None
    lines: list[BomLine] | None = None
    raw_response: str = ""
    error: str | None = None


_LOCATE_BOM_PROMPT = """You are looking at the first {n} pages of a residential
solar permit planset. Identify which page contains the BILL OF MATERIALS — the
table that lists every component (modules, inverters, batteries, racking,
disconnects, etc.) with QUANTITY, DESCRIPTION, and SKU/MODEL columns. It is
usually labeled "PV-1.1", "BILL OF MATERIALS", or "BOM" and contains a
structured table (not a free-text equipment summary).

Return ONLY a single JSON object, no prose:
{{"bom_page": <1-indexed page number>}}"""


_READ_BOM_PROMPT = """This is the BILL OF MATERIALS page from a residential
solar permit planset. Read every line item in the table and return it as
structured JSON.

For each line, extract:
  - qty: integer quantity (e.g. "23", "01" → 1, "03" → 3)
  - description: the description verbatim (manufacturer + model)
  - sku: the SKU / model code (if shown). Use "" if N/A or blank.
  - raw_equipment: the leftmost column verbatim (e.g. "SOLAR PV MODULE",
    "MICRO INVERTERS", "BATTERY", "ATTACHMENT")
  - category: classify into one of:
      module, microinverter, string_inverter, optimizer, mci_rsd,
      battery, gateway, ac_disconnect, dc_disconnect, junction_box,
      combiner, contactor, fuse, breaker, label_kit, meter_socket,
      conductor, conduit, rail, splice, attachment, mid_clamp, end_clamp,
      end_cap, t_bolt, ground_lug, mlpe_mount, other

INCLUDE every line in the table — racking parts too. The downstream code
filters by category. Capturing everything gives the best signal.

OUTPUT — single JSON object only, no prose:

{{
  "lines": [
    {{
      "qty": 23,
      "description": "AMPS-410P-54BB AMPS SOLAR HALF-CUT BLACK",
      "sku": "AMPS-410P-54BB",
      "raw_equipment": "SOLAR PV MODULE",
      "category": "module"
    }},
    {{
      "qty": 11,
      "description": "DURACELL D600-M2A",
      "sku": "D600-M2A",
      "raw_equipment": "MICRO INVERTERS",
      "category": "microinverter"
    }}
  ]
}}"""


def read_planset_bom(
    pdf_path: str | Path,
    work_dir: str | Path,
    *,
    page_range: tuple[int, int] = DEFAULT_PAGE_RANGE,
    model: str = VLM_MODEL,
) -> BomReaderResult:
    """Locate the BOM page in the planset PDF, then read every line item.

    Returns a BomReaderResult. On any failure, ok=False with an error message.
    """
    pdf_path = Path(pdf_path)
    work_dir = Path(work_dir)
    api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        return BomReaderResult(ok=False, error="ANTHROPIC_API_KEY is not set")

    # ---- Pass A: locate BOM page ----
    try:
        locate_pages = _render_pages(pdf_path, page_range,
                                     work_dir / "bom-locate",
                                     scale=RENDER_SCALE_LOCATE)
    except Exception as exc:  # noqa: BLE001
        return BomReaderResult(ok=False, error=f"locate render failed: {exc!r}")
    if not locate_pages:
        return BomReaderResult(ok=False, error="no pages rendered for BOM locate")

    client = Anthropic(api_key=api_key)
    locate_blocks: list[dict[str, Any]] = []
    for i, p in enumerate(locate_pages, start=page_range[0]):
        locate_blocks.append({"type": "text", "text": f"Page {i}:"})
        locate_blocks.append(_encode_image(p))
    locate_blocks.append({"type": "text",
                          "text": _LOCATE_BOM_PROMPT.format(n=len(locate_pages))})
    raw1, err = _call_vlm(client, model, locate_blocks, max_tokens=128)
    if err:
        return BomReaderResult(ok=False, error=err)
    parsed1 = _parse_json(raw1 or "") or {}
    bom_page = parsed1.get("bom_page")
    try:
        bom_page = int(bom_page)
    except (TypeError, ValueError):
        # Castro had BOM at p3. Reasonable default for most plansets.
        bom_page = 3

    # ---- Pass B: read BOM lines ----
    try:
        hires = _render_single_page(pdf_path, bom_page,
                                    work_dir / "bom-read",
                                    scale=RENDER_SCALE_COUNT)
    except Exception as exc:  # noqa: BLE001
        return BomReaderResult(ok=False, error=f"hires render failed: {exc!r}",
                               bom_page=bom_page)
    read_blocks = [
        {"type": "text", "text": f"BOM page (planset page {bom_page}):"},
        _encode_image(hires),
        {"type": "text", "text": _READ_BOM_PROMPT},
    ]
    raw2, err = _call_vlm(client, model, read_blocks, max_tokens=4096)
    if err:
        return BomReaderResult(ok=False, error=err, bom_page=bom_page,
                               raw_response=raw1 or "")
    parsed2 = _parse_json(raw2 or "")
    if not parsed2:
        return BomReaderResult(ok=False, bom_page=bom_page,
                               raw_response=raw2 or "",
                               error="bom-read response did not contain parseable JSON")

    lines_raw = parsed2.get("lines") or []
    lines: list[BomLine] = []
    for ln in lines_raw:
        try:
            qty = int(ln.get("qty", 0) or 0)
        except (TypeError, ValueError):
            qty = 0
        if qty <= 0:
            continue
        lines.append(BomLine(
            qty=qty,
            description=str(ln.get("description", "")).strip(),
            sku=str(ln.get("sku", "")).strip(),
            category=str(ln.get("category", "other")).strip().lower(),
            raw_equipment=str(ln.get("raw_equipment", "")).strip(),
        ))

    return BomReaderResult(
        ok=True,
        bom_page=bom_page,
        lines=lines,
        raw_response=raw2 or "",
    )
