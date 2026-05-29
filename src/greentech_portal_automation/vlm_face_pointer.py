"""VLM-pointed CV-deskew hybrid.

The CV deskew approach (cv_deskew.py) standalone is brittle: it over-fragments
arrays and gets fooled by existing systems / dense detail drawings. The VLM is
reliable at identifying WHICH clusters are real new PV arrays — it just isn't
accurate at fine-grained pixel coordinates.

This module composes both:
  1. VLM call asking for ROUGH face bounding boxes per array (only the new
     installation, excluding existing systems / legends).
  2. CV deskew within each bbox to find rotation + axis-align the crop.
  3. VLM call on the deskewed per-face crops asking for count + orientation
     in the existing row-tag format ("3p", "5L", etc.).

The VLM doesn't need pixel precision — even a bbox that's off by 20% gives CV
enough material to find the dominant grid angle. And the second VLM call sees
a clean, axis-aligned crop of only ONE face at a time, which eliminates the
mixed-orientation overgeneralization failure.
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from anthropic import Anthropic
from PIL import Image

from . import cv_deskew
from .vlm_layout import (
    RENDER_SCALE_COUNT,
    VLM_MODEL,
    _encode_image,
    _parse_json,
    _render_single_page,
)


@dataclass(slots=True)
class FaceBbox:
    face_id: str
    bbox: tuple[int, int, int, int]  # x, y, w, h in image-pixel coords


_BBOX_PROMPT = """This is the photovoltaic site plan from a residential solar
planset. Identify each distinct NEW panel array (face) on this page.

EXCLUDE existing arrays (marked "(E)", "EXISTING", dashed, on detached
structures, in legends, or in the existing-system table).

For each NEW array, return a NORMALIZED bounding box (values in [0.0, 1.0]
relative to image dimensions) that encloses the entire array with a small
margin. Format: [x_min_frac, y_min_frac, x_max_frac, y_max_frac] where 0,0 is
the top-left of the image and 1,1 is the bottom-right.

OUTPUT — single JSON object only, no prose:

{
  "faces": [
    {"face_id": "R1", "bbox_norm": [0.0, 0.0, 0.0, 0.0]},
    {"face_id": "R2", "bbox_norm": [0.0, 0.0, 0.0, 0.0]}
  ]
}

Order faces by size (largest first). The bboxes can be approximate — they
just need to roughly enclose the arrays."""


_PERFACE_PROMPT = """This is a DESKEWED crop of a single NEW solar panel array
from a permit planset. The crop has been rotated so the array is axis-aligned
— the eave is approximately along the bottom edge of the visible array, and
the up-slope direction is approximately upward.

Count the panels in this single face and list each row TOP TO BOTTOM, tagging
orientation:

  • "p" PORTRAIT — long edge runs UP THE SLOPE (panel rectangle TALL)
  • "L" LANDSCAPE — long edge runs ALONG the eave (panel rectangle WIDE)

Since the crop is axis-aligned, you can judge orientation directly from how
the panel rectangles look in the crop. Tall rectangles → portrait. Wide
rectangles → landscape.

OUTPUT — single JSON object only, no prose:

{"face_id": "R<n>", "rows": ["3p", "4p", "5L"]}"""


def _bbox_or_full_page(faces: list[FaceBbox],
                       image: np.ndarray) -> list[FaceBbox]:
    """If VLM returned no faces (or unparseable), default to the entire page
    so downstream code still runs once."""
    if faces:
        return faces
    h, w = image.shape[:2]
    return [FaceBbox(face_id="R1", bbox=(0, 0, w, h))]


def _encode_pil(pil_img: Image.Image) -> dict[str, Any]:
    buf = BytesIO()
    pil_img.save(buf, format="PNG", optimize=True)
    data = base64.standard_b64encode(buf.getvalue()).decode("ascii")
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": data},
    }


def _deskew_within_bbox(page_bgr: np.ndarray,
                        bbox: tuple[int, int, int, int]
                        ) -> tuple[np.ndarray, float] | None:
    """Within a face bbox, find the dominant grid angle and rotate the crop
    to axis-aligned. Returns (rotated_crop, angle_applied_deg) or None when
    no panels are detectable inside the bbox."""
    x, y, w, h = bbox
    H, W = page_bgr.shape[:2]
    pad = 40
    x0 = max(0, x - pad); y0 = max(0, y - pad)
    x1 = min(W, x + w + pad); y1 = min(H, y + h + pad)
    crop = page_bgr[y0:y1, x0:x1]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    panels = cv_deskew._find_panel_candidates(gray)  # noqa: SLF001
    if not panels:
        # No detectable panel rectangles inside the bbox — return the un-rotated
        # crop so the per-face VLM call can still try.
        return crop.copy(), 0.0
    clusters = cv_deskew._cluster_panels(panels)  # noqa: SLF001
    if not clusters:
        return crop.copy(), 0.0
    main_cluster = max(clusters, key=len)
    angle = cv_deskew._grid_angle(main_cluster)  # noqa: SLF001
    ch_c, cw_c = crop.shape[:2]
    M = cv2.getRotationMatrix2D((cw_c / 2, ch_c / 2), -angle, 1.0)
    abs_cos = abs(M[0, 0]); abs_sin = abs(M[0, 1])
    new_w = int(ch_c * abs_sin + cw_c * abs_cos)
    new_h = int(ch_c * abs_cos + cw_c * abs_sin)
    M[0, 2] += (new_w / 2) - (cw_c / 2)
    M[1, 2] += (new_h / 2) - (ch_c / 2)
    rotated = cv2.warpAffine(crop, M, (new_w, new_h),
                             flags=cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_CONSTANT,
                             borderValue=(255, 255, 255))
    return rotated, angle


def _call_vlm(client: Anthropic, blocks: list[dict[str, Any]],
              max_tokens: int, model: str) -> str | None:
    try:
        resp = client.messages.create(
            model=model, max_tokens=max_tokens,
            messages=[{"role": "user", "content": blocks}],
        )
    except Exception:  # noqa: BLE001
        return None
    return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")


def extract_layout_via_pointer(
    pdf_path: str | Path,
    layout_page: int,
    work_dir: str | Path,
    *,
    model: str = VLM_MODEL,
) -> dict[str, Any] | None:
    """Run the VLM-pointed CV-deskew pipeline. Returns a dict in the same
    shape vlm_layout.extract_layout returns its result.face_breakdown:
      {"panels_total": int, "face_breakdown": [{"face_id": str, "rows": [str, ...]}, ...]}
    Returns None when the pipeline can't complete (network / parse / no faces).
    """
    pdf_path = Path(pdf_path)
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        return None
    client = Anthropic(api_key=api_key)

    # ---- Step 1: render page + ask VLM for face bboxes ----
    hires_path = _render_single_page(pdf_path, layout_page, work_dir / "hires",
                                     scale=RENDER_SCALE_COUNT)
    bbox_blocks = [
        {"type": "text", "text": "Layout page:"},
        _encode_image(hires_path),
        {"type": "text", "text": _BBOX_PROMPT},
    ]
    raw_bbox = _call_vlm(client, bbox_blocks, max_tokens=512, model=model)
    if not raw_bbox:
        return None
    parsed_bbox = _parse_json(raw_bbox) or {}
    raw_faces = parsed_bbox.get("faces") or []
    # Load image first so we know the pixel dimensions for normalization.
    page_bgr = cv2.imread(str(hires_path))
    if page_bgr is None:
        return None
    H, W = page_bgr.shape[:2]
    faces: list[FaceBbox] = []
    for f in raw_faces:
        bbox = f.get("bbox_norm") or f.get("bbox") or []
        try:
            # Accept either [x0_frac, y0_frac, x1_frac, y1_frac] in [0,1]
            # OR legacy pixel [x, y, w, h] (back-compat for run-throughs).
            vals = [float(b) for b in bbox]
            if len(vals) != 4:
                continue
            if all(0.0 <= v <= 1.0 for v in vals):
                # normalized x0,y0,x1,y1
                x0 = int(vals[0] * W); y0 = int(vals[1] * H)
                x1 = int(vals[2] * W); y1 = int(vals[3] * H)
                x, y, bw, bh = x0, y0, max(0, x1 - x0), max(0, y1 - y0)
            else:
                # legacy pixel x,y,w,h — keep as-is
                x, y, bw, bh = int(vals[0]), int(vals[1]), int(vals[2]), int(vals[3])
            if bw <= 0 or bh <= 0:
                continue
            faces.append(FaceBbox(face_id=str(f.get("face_id", f"R{len(faces)+1}")),
                                  bbox=(x, y, bw, bh)))
        except (TypeError, ValueError, IndexError):
            continue

    # ---- Step 2: deskew per face ----
    faces = _bbox_or_full_page(faces, page_bgr)

    perface_results: list[dict[str, Any]] = []
    total = 0
    for face in faces:
        deskew_result = _deskew_within_bbox(page_bgr, face.bbox)
        if deskew_result is None:
            continue
        rotated, angle = deskew_result
        out_path = work_dir / f"face_{face.face_id}_deskew.png"
        cv2.imwrite(str(out_path), rotated)
        # Downscale crop to bound token cost — face crops are still large.
        pil = Image.open(out_path)
        if max(pil.size) > 1500:
            ratio = 1500 / max(pil.size)
            pil = pil.resize((int(pil.size[0] * ratio),
                              int(pil.size[1] * ratio)),
                             Image.LANCZOS)
        # ---- Step 3: per-face VLM count + orientation ----
        face_blocks = [
            {"type": "text", "text": f"Deskewed crop of face {face.face_id}:"},
            _encode_pil(pil),
            {"type": "text", "text": _PERFACE_PROMPT},
        ]
        raw_face = _call_vlm(client, face_blocks, max_tokens=512, model=model)
        if not raw_face:
            continue
        parsed_face = _parse_json(raw_face) or {}
        rows = parsed_face.get("rows") or []
        # Tally panels from row tag strings like "3p" / "5L".
        for tag in rows:
            digits = "".join(c for c in str(tag) if c.isdigit())
            if digits:
                total += int(digits)
        perface_results.append({
            "face_id": face.face_id,
            "rows": [str(r) for r in rows],
        })

    if not perface_results:
        return None
    return {"panels_total": total, "face_breakdown": perface_results}
