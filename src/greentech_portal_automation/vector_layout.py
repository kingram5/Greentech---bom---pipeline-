"""Vector-first layout extraction from planset PDFs.

Walks the layout page's `rect` primitives and identifies panel-shaped rectangles
by aspect ratio + size clustering. Then union-finds them into roof-face clusters,
and within each face splits into rows by perpendicular-axis binning.

When the engineer's CAD tool exports panels as individual rectangles (Steven
Doyle's planset is the canonical example), this returns a perfect count + a
per-face row breakdown with exact panel positions. When the panels are drawn as
polygons / paths / grouped objects, this finds nothing useful and the caller
should fall back to the VLM extractor.

The orientation tag we emit reflects DRAWING-SPACE aspect (panel rectangle taller
than wide → "p"; wider than tall → "L"). On rotated roof faces this may not
match physical-roof orientation; the caller (or VLM eave-aware orientation pass)
needs to translate. We mark this on the result with `face_rotation_estimate`.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pdfplumber

# Panel-shaped rect: aspect ratio (long/short) between these bounds. Real solar
# panels are 1.5:1 to 1.6:1; CAD drawings often soften to 1.25-1.45 depending
# on the symbol library.
_ASPECT_MIN = 1.10
_ASPECT_MAX = 1.50
# Rect smaller than this is too small to be a panel symbol on the page.
_MIN_PANEL_DIM = 5.0
# Rect larger than this is some kind of full-page frame, not a panel.
_MAX_PANEL_DIM = 80.0
# Same area bucket = same panel-symbol size (50pt² granularity, ±75pt² tolerance).
_AREA_BUCKET = 50
_AREA_TOLERANCE = 75


@dataclass(slots=True)
class VectorRow:
    panels: int
    orientation: str  # "p" or "L" — drawing-space


@dataclass(slots=True)
class VectorFace:
    face_id: str
    rows: list[VectorRow]
    bbox: tuple[float, float, float, float]  # x0, y0, x1, y1
    rotation_estimate_deg: float  # 0 = axis-aligned; nonzero suggests rotated roof

    def total(self) -> int:
        return sum(r.panels for r in self.rows)


@dataclass(slots=True)
class VectorResult:
    ok: bool
    panels_total: int = 0
    faces: list[VectorFace] | None = None
    candidate_count: int = 0
    confidence: str = "low"  # "high" | "medium" | "low"
    reason: str = ""

    def as_face_breakdown(self) -> list[dict[str, Any]]:
        """Match VLM's face_breakdown shape: list of {face_id, rows: ["3p", "4p"]}."""
        out: list[dict[str, Any]] = []
        for f in self.faces or []:
            out.append({
                "face_id": f.face_id,
                "rows": [f"{r.panels}{r.orientation}" for r in f.rows],
            })
        return out


def _aspect_filter(rects: list[dict]) -> list[dict]:
    """Keep rects whose aspect ratio is panel-like."""
    out: list[dict] = []
    for r in rects:
        w, h = r["width"], r["height"]
        if w < _MIN_PANEL_DIM or h < _MIN_PANEL_DIM:
            continue
        if w > _MAX_PANEL_DIM or h > _MAX_PANEL_DIM:
            continue
        long_s = max(w, h)
        short_s = min(w, h)
        if short_s <= 0:
            continue
        aspect = long_s / short_s
        if _ASPECT_MIN < aspect < _ASPECT_MAX:
            out.append({"w": w, "h": h, "x": r["x0"], "y": r["y0"], "area": w * h})
    return out


def _dominant_size(panels: list[dict]) -> list[dict]:
    """Filter to the dominant area bucket (the real panel symbol size)."""
    if not panels:
        return []
    buckets = Counter(round(p["area"] / _AREA_BUCKET) * _AREA_BUCKET for p in panels)
    dominant_area, _ = buckets.most_common(1)[0]
    return [p for p in panels if abs(p["area"] - dominant_area) < _AREA_TOLERANCE]


def _cluster_faces(panels: list[dict]) -> list[list[dict]]:
    """Union-find panels into face clusters by adjacency."""
    if not panels:
        return []
    avg_pitch = sum(max(p["w"], p["h"]) for p in panels) / len(panels)
    threshold = avg_pitch * 1.5
    n = len(panels)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[ri] = rj

    for i in range(n):
        for j in range(i + 1, n):
            dx = abs(panels[i]["x"] - panels[j]["x"])
            dy = abs(panels[i]["y"] - panels[j]["y"])
            if dx < threshold and dy < threshold:
                union(i, j)

    groups: dict[int, list[dict]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(panels[i])
    return list(groups.values())


def _detect_rows(face_panels: list[dict]) -> list[VectorRow]:
    """Within a face, group panels into rows.

    Strategy: panels share a row if their primary coordinate (along the row axis)
    is close. Try both axes; pick the one that produces the fewest, tightest rows.
    Row orientation tag follows the panel's drawing-space aspect (h>w → portrait).
    """
    if not face_panels:
        return []
    avg_dim = sum((p["w"] + p["h"]) / 2 for p in face_panels) / len(face_panels)
    bin_tol = avg_dim * 0.6  # panels within 60% of avg dim share a row

    def bin_along(axis: str) -> list[list[dict]]:
        sorted_p = sorted(face_panels, key=lambda p: p[axis])
        bins: list[list[dict]] = []
        for p in sorted_p:
            placed = False
            for b in bins:
                if abs(b[0][axis] - p[axis]) < bin_tol:
                    b.append(p)
                    placed = True
                    break
            if not placed:
                bins.append([p])
        return bins

    # Try both axes; pick the binning that yields fewer rows (denser packing).
    by_y = bin_along("y")  # rows go horizontally → panels share y
    by_x = bin_along("x")  # rows go vertically → panels share x
    bins = by_y if len(by_y) <= len(by_x) else by_x

    rows: list[VectorRow] = []
    for bin_panels in bins:
        # Orientation: majority of panels in the bin's drawing-space aspect.
        p_count = sum(1 for p in bin_panels if p["h"] > p["w"])
        L_count = sum(1 for p in bin_panels if p["w"] > p["h"])
        orient = "p" if p_count >= L_count else "L"
        rows.append(VectorRow(panels=len(bin_panels), orientation=orient))
    return rows


def extract_layout(
    pdf_path: str | Path,
    layout_page: int,
    *,
    panels_expected: int | None = None,
    confidence_window: int = 2,
) -> VectorResult:
    """Run vector layout extraction on a known layout page.

    panels_expected: text-extracted total. Used to compute confidence — if
      the vector total matches within confidence_window, confidence='high'.
    """
    pdf_path = Path(pdf_path)
    try:
        with pdfplumber.open(str(pdf_path)) as pdf:
            if layout_page < 1 or layout_page > len(pdf.pages):
                return VectorResult(ok=False, reason=f"layout_page {layout_page} out of range")
            page = pdf.pages[layout_page - 1]
            rects = page.rects
    except Exception as exc:  # noqa: BLE001
        return VectorResult(ok=False, reason=f"pdfplumber failed: {exc!r}")

    candidates = _aspect_filter(rects)
    candidate_count = len(candidates)
    if not candidates:
        return VectorResult(ok=False, candidate_count=0,
                            reason="no panel-shaped rectangles on layout page")

    panels = _dominant_size(candidates)
    if not panels:
        return VectorResult(ok=False, candidate_count=candidate_count,
                            reason="no dominant size bucket")

    clusters = _cluster_faces(panels)
    # Drop singletons — almost always legend symbols / placeholders.
    real_clusters = [c for c in clusters if len(c) >= 2]
    if not real_clusters:
        return VectorResult(ok=False, candidate_count=candidate_count,
                            reason="all clusters are singletons (likely legend only)")

    real_clusters.sort(key=lambda c: -len(c))
    faces: list[VectorFace] = []
    for idx, cluster in enumerate(real_clusters, start=1):
        rows = _detect_rows(cluster)
        xs = [p["x"] for p in cluster]
        ys = [p["y"] for p in cluster]
        # Rotation estimate placeholder — left at 0 for now. Real impl would PCA
        # the cluster's bbox principal axes. Captured here so the VLM eave-pass
        # downstream knows whether to suspect rotation.
        faces.append(VectorFace(
            face_id=f"R{idx}",
            rows=rows,
            bbox=(min(xs), min(ys), max(xs), max(ys)),
            rotation_estimate_deg=0.0,
        ))

    total = sum(f.total() for f in faces)
    confidence = "low"
    if panels_expected is not None and panels_expected > 0:
        delta = abs(total - panels_expected)
        if delta <= confidence_window:
            confidence = "high"
        elif delta <= 5:
            confidence = "medium"

    return VectorResult(
        ok=True,
        panels_total=total,
        faces=faces,
        candidate_count=candidate_count,
        confidence=confidence,
        reason=f"matched={total}, expected={panels_expected}",
    )
