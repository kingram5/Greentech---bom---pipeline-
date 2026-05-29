"""VLM-based planset layout extraction.

Two-pass design:
  Pass 1 (locate)  — render pages 1..6 at low DPI, ask Claude to identify the
                     site-plan page only.
  Pass 2 (count)   — re-render that single page at high DPI, ask Claude to do
                     the panel count + per-face row breakdown WITH per-row
                     oriented bounding-box corners. NO orientation question.
                     Orientation is solved in Python from the corners.

The orientation decision uses the row-footprint solver: for a row of N panels,
the physical aspect ratio is either (N×44.65)/67.79 ≈ 0.66·N (portrait) or
(N×67.79)/44.65 ≈ 1.52·N (landscape). Whichever is closer to the observed row
aspect wins. Rotation-independent because we measure long-edge / short-edge of
the oriented row rectangle, not page-axis width/height.

Reference: SYNOPSIS_FOR_OUTSIDE_AI.md responses from Claude Opus 4.8 / GPT 5.5
/ Gemini 3.1 Pro — all three converged on "geometry over VLM semantics."
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from anthropic import Anthropic

from PIL import Image  # used for downscaling reference images to control token cost

# Sonnet 4.6 is our default. Opus 4.7 available for stubborn plansets.
VLM_MODEL = "claude-sonnet-4-6"
# Pages 1-6 cover cover/notes/BOM/site-plan/electrical on every Dawn-to-Dusk
# style we've seen. Cap to keep token cost predictable.
DEFAULT_PAGE_RANGE = (1, 7)  # render pages 1..6
RENDER_SCALE_LOCATE = 2.0   # ~144 dpi — enough for "which page is the site plan?"
RENDER_SCALE_COUNT = 4.17   # ~300 dpi — needed to see panel boundaries clearly


@dataclass(slots=True)
class VlmResult:
    ok: bool
    panels_total: int = 0
    face_breakdown: list[dict[str, Any]] | None = None
    layout_page: int | None = None
    raw_response: str = ""
    error: str | None = None


def _render_pages(pdf_path: Path, page_range: tuple[int, int],
                  out_dir: Path, *, scale: float) -> list[Path]:
    """Render the requested page range as PNGs at the given scale."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf = pdfium.PdfDocument(str(pdf_path))
    rendered: list[Path] = []
    try:
        end = min(page_range[1], len(pdf) + 1)
        for page_num in range(page_range[0], end):
            page = pdf[page_num - 1]
            pil = page.render(scale=scale).to_pil()
            out = out_dir / f"page_{page_num:02d}_s{scale:g}.png"
            pil.save(out, "PNG", optimize=True)
            rendered.append(out)
    finally:
        pdf.close()
    return rendered


def _render_single_page(pdf_path: Path, page_num: int, out_dir: Path,
                        *, scale: float) -> Path:
    """Render a single page at the requested scale."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        page = pdf[page_num - 1]
        pil = page.render(scale=scale).to_pil()
        out = out_dir / f"page_{page_num:02d}_hires.png"
        pil.save(out, "PNG", optimize=True)
        return out
    finally:
        pdf.close()


def _encode_image(path: Path, *, max_dim: int | None = None) -> dict[str, Any]:
    """Return an Anthropic-API-shaped image block.

    If max_dim is set, downscale the image so its largest side fits within
    max_dim pixels. Used for in-context reference images to keep token cost
    bounded — the target image stays at full resolution.
    """
    if max_dim is None:
        data = base64.standard_b64encode(path.read_bytes()).decode("ascii")
    else:
        with Image.open(path) as im:
            longest = max(im.size)
            if longest > max_dim:
                ratio = max_dim / longest
                new_size = (int(im.size[0] * ratio), int(im.size[1] * ratio))
                im = im.resize(new_size, Image.LANCZOS)
            from io import BytesIO
            buf = BytesIO()
            im.save(buf, format="PNG", optimize=True)
            data = base64.standard_b64encode(buf.getvalue()).decode("ascii")
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": data},
    }


_LOCATE_PROMPT = """You are looking at the first {n} pages of a residential
solar permit planset. Identify which page is the photovoltaic SITE PLAN LAYOUT
— the top-down roof view that shows where the panels will be installed, drawn
as a grid of rectangles on the roof outline. It is usually labeled PV-2,
"SITE PLAN", or "ROOF PLAN & MODULES" and contains the panel array on the roof
shape (not wiring/electrical diagrams, not the cover page, not the BOM table).

If multiple pages qualify, pick the one showing the clearest top-down view of
ALL panel rows with the roof outline.

Return ONLY a single JSON object, no prose:
{{"layout_page": <1-indexed page number>}}"""


# In-context reference examples — calibrate the VLM's orientation reasoning by
# showing it two correctly-tagged plansets before the target.
_REFERENCE_ROOT = Path(__file__).resolve().parent.parent.parent / "data" / "vlm-reference"
_REFERENCE_AXIS_ALIGNED = _REFERENCE_ROOT / "synthia-portrait-axis-aligned.png"
_REFERENCE_ROTATED = _REFERENCE_ROOT / "steven-portrait-rotated-faces.png"
_REFERENCE_MIXED = _REFERENCE_ROOT / "scott-mixed-orientation.png"

_REFERENCE_PROMPT_AXIS = """REFERENCE EXAMPLE #1 — axis-aligned roof.
This planset's correct answer is:
{
  "panels_total": 17,
  "face_breakdown": [
    {"face_id": "R1", "rows": ["3p", "3p", "3p"]},
    {"face_id": "R2", "rows": ["4p", "4p"]}
  ]
}
Both faces are PORTRAIT — each panel's long edge runs UP the slope (perpendicular
to the eave at the bottom of each face). The drawing happens to be axis-aligned
so portrait panels look TALL on the page."""

_REFERENCE_PROMPT_ROTATED = """REFERENCE EXAMPLE #2 — ROTATED ROOF FACES (the
hard case). This planset's correct answer is:
{
  "panels_total": 29,
  "face_breakdown": [
    {"face_id": "R1", "rows": ["8p"]},
    {"face_id": "R2", "rows": ["6p", "6p", "3p", "3p", "3p"]}
  ]
}
ALL 29 panels are PHYSICALLY PORTRAIT — every panel's long edge runs up its
own roof's slope. SOME of the faces are drawn at an angle on the page, so the
panels APPEAR wide / landscape in page coordinates — but on the actual roof
they are portrait. This is the trap to avoid: page-coordinate aspect lies on
rotated faces. Always reason about the eave of each face, not the page X/Y axes."""


_COUNT_PROMPT = """This is the photovoltaic site plan from a residential solar
planset. Count every solar panel drawn on this page. The planset text suggests
~{expected} panels but treat the drawing as the source of truth.

CRITICAL — PHYSICAL ORIENTATION, NOT DRAWING ORIENTATION:
Roof faces are often drawn at an ANGLE on the page (rotated to fit the sheet).
When that happens, a physically-portrait panel can look "wide" in the drawing,
and a physically-landscape panel can look "tall." Don't be fooled by page
coordinates. Reason about the ROOF, not the page.

Process per face:
  STEP A. Identify the EAVE (gutter edge) of that face. It is the LOWER edge of
          the roof plane where water drains — usually a long unbroken line at
          the bottom of the panel block, possibly drawn at an angle. The eave
          may not be horizontal in the drawing if the face is rotated.

  STEP B. Identify the RAKE direction (perpendicular to the eave, up the slope).

  STEP C. For each panel, determine: is the panel's LONG edge parallel to the
          EAVE (LANDSCAPE), or perpendicular to the eave / parallel to the
          RAKE (PORTRAIT)?

This gives you the PHYSICAL orientation as installed on the roof.

CRITICAL — NEW vs EXISTING PANELS:
Many plansets show an existing PV system on the same drawing alongside the new
installation being permitted. Existing panels are typically:
  • Dashed/hatched/grayed-out (vs solid for new)
  • Labeled "(E)" or "EXISTING" near the array
  • In a separate roof structure (detached garage, guest house, shed)
  • Mentioned in a legend like "EXISTING SYSTEM SCOPE"

COUNT ONLY THE NEW PANELS. Exclude existing arrays. Look for "(N)" or "NEW".

ORIENTATION TAGS (real panel ≈ {p_long_in}" × {p_short_in}", aspect {p_aspect:.2f}:1):
  • "p" PORTRAIT — long edge runs UP THE SLOPE (rake direction), short edge
    parallel to the eave.
  • "L" LANDSCAPE — long edge runs ALONG the eave, short edge up the slope.

CONSERVATIVE DEFAULT — when in doubt, tag the row "L". Landscape rows are
~50% longer than portrait rows of the same panel count, so the resulting
racking BOM oversizes rather than undersizes. ONLY tag "p" when you can
clearly see the panel's long edge running UP the roof slope — perpendicular
to the eave. Any ambiguity → "L".

COUNTING METHODOLOGY:
1. Find each distinct NEW roof face (separated by ridges, valleys, setbacks).
2. For each face, scan TOP TO BOTTOM and list every row of panels.
3. For EACH row, tag the orientation per the rules above, then count panels.
4. Sum all rows across all faces.

OUTPUT — single JSON object, no prose:

{{
  "panels_total": <integer>,
  "face_breakdown": [
    {{"face_id": "R1", "rows": ["3p", "4p"]}},
    {{"face_id": "R2", "rows": ["5L", "5L", "2L"]}}
  ]
}}

Self-check before answering:
- Did you exclude any EXISTING / (E) arrays?
- Does sum(row counts) == panels_total?
- For each face, did you identify the EAVE FIRST, then tag orientation by the
  long edge's direction relative to that eave?
- Are face boundaries at real roof breaks?"""


def _panel_long_edge_angle(panel_corners: list) -> float | None:
    """Given 4 corners of a panel, return the angle (radians) of its long edge.

    Computes the two side lengths from sequential corner distances, picks the
    longer side, returns its angle in [0, π) (treating directions and their
    flips as equivalent).
    """
    if not panel_corners or len(panel_corners) != 4:
        return None
    try:
        pts = [(float(c[0]), float(c[1])) for c in panel_corners]
    except (TypeError, ValueError, IndexError):
        return None
    # Two adjacent sides (assume convex quadrilateral, sequential winding).
    side_ab = (pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
    side_bc = (pts[2][0] - pts[1][0], pts[2][1] - pts[1][1])
    len_ab = math.hypot(*side_ab)
    len_bc = math.hypot(*side_bc)
    if len_ab <= 0 and len_bc <= 0:
        return None
    long_vec = side_ab if len_ab >= len_bc else side_bc
    if long_vec[0] == 0 and long_vec[1] == 0:
        return None
    angle = math.atan2(long_vec[1], long_vec[0]) % math.pi
    return angle


def _line_angle(axis_pts: list) -> float | None:
    """Return the angle (radians, [0, π)) of a 2-point line segment."""
    if not axis_pts or len(axis_pts) != 2:
        return None
    try:
        x1, y1 = float(axis_pts[0][0]), float(axis_pts[0][1])
        x2, y2 = float(axis_pts[1][0]), float(axis_pts[1][1])
    except (TypeError, ValueError, IndexError):
        return None
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return None
    return math.atan2(dy, dx) % math.pi


def _solve_row_orientation(row_axis: list, sample_panel: list,
                           n_panels: int
                           ) -> tuple[str | None, float]:
    """Decide portrait vs landscape from the angle between the panel's long
    edge and the row's long axis.

      angle near 0   → long edge ∥ row axis  → LANDSCAPE
      angle near π/2 → long edge ⊥ row axis  → PORTRAIT

    Returns (label, confidence). label ∈ {"p", "L", None}. None when geometry
    is missing — caller falls back to face majority. N=1 rows are NOT special
    here: a single-panel row still gives a clean angle relationship as long as
    the row_axis is provided.
    """
    if n_panels < 1:
        return None, 0.0
    panel_angle = _panel_long_edge_angle(sample_panel)
    row_angle = _line_angle(row_axis)
    if panel_angle is None or row_angle is None:
        return None, 0.0
    # Smallest angle between two undirected lines, in [0, π/2].
    delta = abs(panel_angle - row_angle)
    delta = min(delta, math.pi - delta)
    # 45° is the boundary. Confidence = how far from 45°.
    half_pi = math.pi / 2
    confidence = abs(delta - math.pi / 4) / (math.pi / 4)  # 0..1
    label = "L" if delta < math.pi / 4 else "p"
    return label, confidence


def _resolve_face_breakdown(parsed: dict[str, Any],
                            panel_long: float = 67.79,
                            panel_short: float = 44.65,
                            ) -> tuple[int, list[dict[str, Any]]]:
    """Convert the VLM's row-axis + sample-panel face_breakdown into the row-tag
    format downstream code expects.

    Each row's orientation is the angle between its sample panel's long edge
    and its row axis. No panel-dimension dependency — orientation comes from
    the geometric relationship alone.

    Rows with missing/bad geometry fall through to face-majority; an all-missing
    face defaults to "L" (conservative landscape oversize).
    """
    out_faces: list[dict[str, Any]] = []
    total = 0
    for face in parsed.get("face_breakdown") or []:
        rows_in = face.get("rows") or []
        solved: list[tuple[int, str | None, float]] = []
        majority_pool: list[str] = []
        for row in rows_in:
            n = int(row.get("panels", 0) or 0)
            row_axis = row.get("row_axis") or []
            sample = row.get("sample_panel") or []
            label, conf = _solve_row_orientation(row_axis, sample, n)
            solved.append((n, label, conf))
            if label is not None:
                majority_pool.append(label)
            total += n
        if majority_pool:
            face_majority = ("p" if majority_pool.count("p") > majority_pool.count("L")
                             else "L")
        else:
            face_majority = "L"
        out_rows: list[str] = []
        for n, label, _conf in solved:
            if label is None:
                label = face_majority
            out_rows.append(f"{n}{label}")
        out_faces.append({"face_id": str(face.get("face_id", "R?")), "rows": out_rows})
    return total, out_faces


def _call_vlm(client: Anthropic, model: str, blocks: list[dict[str, Any]],
              max_tokens: int = 2048) -> tuple[str | None, str | None]:
    """Wrapper around messages.create that returns (raw_text, error)."""
    try:
        resp = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            messages=[{"role": "user", "content": blocks}],
        )
    except Exception as exc:  # noqa: BLE001
        return None, f"anthropic API call failed: {exc!r}"
    raw = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    return raw, None


def extract_layout(
    pdf_path: str | Path,
    panels_expected: int,
    work_dir: str | Path,
    *,
    page_range: tuple[int, int] = DEFAULT_PAGE_RANGE,
    model: str = VLM_MODEL,
    panel_long_in: float = 67.79,
    panel_short_in: float = 44.65,
    try_vector: bool = True,
) -> VlmResult:
    """Vector-first hybrid layout extraction.

    Stage 1 (locate, low DPI, all pages): VLM identifies the layout page.
    Stage 2a (vector, free, fast): try PDF rect primitives on the located page.
              When the engineer's CAD tool exports panels as individual rects,
              this returns exact counts with no API call.
    Stage 2b (count, high DPI, single page): VLM fallback if vector misses.

    `try_vector=False` forces pure-VLM mode for benchmarking comparisons.
    """
    pdf_path = Path(pdf_path)
    work_dir = Path(work_dir)
    api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        return VlmResult(ok=False, error="ANTHROPIC_API_KEY is not set")

    # --- PASS 1: locate ---
    try:
        locate_pages = _render_pages(pdf_path, page_range,
                                     work_dir / "vlm-locate", scale=RENDER_SCALE_LOCATE)
    except Exception as exc:  # noqa: BLE001
        return VlmResult(ok=False, error=f"locate-render failed: {exc!r}")
    if not locate_pages:
        return VlmResult(ok=False, error="no pages rendered (locate)")

    client = Anthropic(api_key=api_key)
    locate_blocks: list[dict[str, Any]] = []
    for i, p in enumerate(locate_pages, start=page_range[0]):
        locate_blocks.append({"type": "text", "text": f"Page {i}:"})
        locate_blocks.append(_encode_image(p))
    locate_blocks.append({"type": "text",
                          "text": _LOCATE_PROMPT.format(n=len(locate_pages))})

    raw1, err = _call_vlm(client, model, locate_blocks, max_tokens=256)
    if err:
        return VlmResult(ok=False, error=err)
    parsed1 = _parse_json(raw1 or "") or {}
    layout_page = parsed1.get("layout_page")
    try:
        layout_page = int(layout_page)
    except (TypeError, ValueError):
        # Fallback: PV-2 is page 4 in most plansets we've seen.
        layout_page = 4

    # --- STAGE 2a: vector-first ---
    if try_vector:
        try:
            from . import vector_layout
            vec = vector_layout.extract_layout(
                pdf_path, layout_page=layout_page,
                panels_expected=panels_expected, confidence_window=2,
            )
            if vec.ok and vec.confidence == "high":
                return VlmResult(
                    ok=True,
                    panels_total=vec.panels_total,
                    face_breakdown=vec.as_face_breakdown(),
                    layout_page=layout_page,
                    raw_response=f"[vector-path] {vec.reason}",
                )
        except Exception:  # noqa: BLE001 — vector is opportunistic
            pass

    # --- STAGE 2b: VLM count (high DPI, single page) ---
    try:
        hires_path = _render_single_page(
            pdf_path, layout_page, work_dir / "vlm-count",
            scale=RENDER_SCALE_COUNT,
        )
    except Exception as exc:  # noqa: BLE001
        return VlmResult(ok=False, error=f"hires-render failed: {exc!r}",
                         layout_page=layout_page, raw_response=raw1 or "")

    # Build the count message: 2 reference (calibration) images first, then
    # the target. References are downscaled to 1500px max side to bound cost.
    count_blocks: list[dict[str, Any]] = []
    if _REFERENCE_AXIS_ALIGNED.exists():
        count_blocks.append({"type": "text", "text": _REFERENCE_PROMPT_AXIS})
        count_blocks.append(_encode_image(_REFERENCE_AXIS_ALIGNED, max_dim=1500))
    if _REFERENCE_ROTATED.exists():
        count_blocks.append({"type": "text", "text": _REFERENCE_PROMPT_ROTATED})
        count_blocks.append(_encode_image(_REFERENCE_ROTATED, max_dim=1500))
    # NOTE: mixed-orientation reference (Scott Design) was tested and regressed
    # the score (V5 7/10 vs V4 8/10) — VLM applied mixed-orientation logic
    # incorrectly to previously-good cases. Keeping only the 2 strong references.
    count_blocks.extend([
        {"type": "text",
         "text": f"=== TARGET PLANSET — site plan (planset page {layout_page}) ==="},
        _encode_image(hires_path),
        {"type": "text", "text": _COUNT_PROMPT.format(
            expected=panels_expected,
            p_long_in=f"{panel_long_in:.2f}",
            p_short_in=f"{panel_short_in:.2f}",
            p_aspect=panel_long_in / panel_short_in if panel_short_in else 1.5,
        )},
    ])
    # Allow more tokens since each row now carries 4 corner pairs.
    raw2, err = _call_vlm(client, model, count_blocks, max_tokens=4096)
    if err:
        return VlmResult(ok=False, error=err, layout_page=layout_page)
    parsed2 = _parse_json(raw2 or "")
    if not parsed2:
        return VlmResult(ok=False, layout_page=layout_page, raw_response=raw2 or "",
                         error="count-pass response did not contain parseable JSON")

    # Detect the new geometry-based schema vs the legacy string-tag schema.
    # If row entries are dicts (carry row_axis + sample_panel), run the
    # geometric solver. Otherwise pass through (legacy fixtures).
    face_list = parsed2.get("face_breakdown") or []
    uses_geometry = (
        face_list
        and (face_list[0].get("rows") or [])
        and isinstance((face_list[0]["rows"] or [None])[0], dict)
    )
    if uses_geometry:
        total, resolved_faces = _resolve_face_breakdown(
            parsed2, panel_long_in, panel_short_in
        )
        return VlmResult(
            ok=True,
            panels_total=total,
            face_breakdown=resolved_faces,
            layout_page=layout_page,
            raw_response=raw2 or "",
        )
    return VlmResult(
        ok=True,
        panels_total=int(parsed2.get("panels_total", 0) or 0),
        face_breakdown=face_list,
        layout_page=layout_page,
        raw_response=raw2 or "",
    )


def _parse_json(raw: str) -> dict[str, Any] | None:
    """Pull the first JSON object out of the VLM's response."""
    # Direct parse first.
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    # Strip ```json fences if present.
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            pass
    # Last resort: grab the largest {...} block.
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    return None
