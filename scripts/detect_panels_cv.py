"""Computer-vision panel/row detector for RASTER residential plansets.

The vector detector (detect_panel_gaps.py) only works when panels are drawn as
PDF vector rects. Many residential plansets flatten the array to a raster image
(e.g. 1064077, 1115803), where panels appear as colored grid cells. This module
detects panels from a rendered image instead.

Pipeline:
1. Mask the panel-grid color (blue/cyan/etc — saturated, not black roof lines or
   orange setback hatching).
2. Dilate to close small gaps in the grid lines.
3. Invert -> the enclosed white cells become foreground blobs.
4. connectedComponentsWithStats -> filter blobs by area + aspect ratio = panels.
5. Cluster panel centroids spatially into faces (gap-based), then into rows by Y
   within each face.

Output: faces -> rows -> panels-per-row, plus total rows (= ground-lug count).

Usage:
    python scripts/detect_panels_cv.py <image.png> [--debug]
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np


@dataclass
class Panel:
    x: float  # centroid x
    y: float  # centroid y
    w: float  # minAreaRect width
    h: float  # minAreaRect height
    angle: float = 0.0  # minAreaRect rotation, normalized to [-45, 45]

    @property
    def orientation(self) -> str:
        return "L" if self.w >= self.h else "p"


@dataclass
class Face:
    panels: list[Panel] = field(default_factory=list)
    rows: list[list[Panel]] = field(default_factory=list)
    # Override per-panel orientation label when set (from dimension cross-check).
    orient_override: str | None = None


def apply_orientation_crosscheck(
    faces: list[Face], panel_length_in: float, panel_width_in: float
) -> None:
    """For each face, compare face bbox aspect to expected portrait vs landscape
    aspect using module dimensions and grid shape. Overrides per-face orientation
    label when the cross-check disagrees with the per-panel aspect heuristic.

    Reason: drawings (esp. Simplicity Power's) render panel cells roughly square,
    so per-panel aspect (w >= h) isn't reliable. Face geometry is.
    """
    if not panel_length_in or not panel_width_in:
        return
    long_edge = max(panel_length_in, panel_width_in)
    short_edge = min(panel_length_in, panel_width_in)
    for f in faces:
        if not f.rows or not f.panels:
            continue
        xs_lo = [p.x - p.w / 2 for p in f.panels]
        xs_hi = [p.x + p.w / 2 for p in f.panels]
        ys_lo = [p.y - p.h / 2 for p in f.panels]
        ys_hi = [p.y + p.h / 2 for p in f.panels]
        face_w = max(xs_hi) - min(xs_lo)
        face_h = max(ys_hi) - min(ys_lo)
        if face_h <= 0 or face_w <= 0:
            continue
        face_aspect = face_w / face_h
        N = max(len(r) for r in f.rows)
        R = len(f.rows)
        # Compute expected face aspect for each (orientation, row-direction)
        # hypothesis; pick the one closest to the measured face aspect.
        # Portrait panels: along-row dimension = width (short); cross-row = length (long).
        # Landscape panels: along-row = length; cross-row = width.
        # priority: portrait wins ties (residential default, and for square grids
        # like 3x3 both orientations produce identical face aspect).
        priority = {"p": 0, "L": 1}
        candidates: list[tuple[float, int, str]] = []
        for orient, along, cross in (
            ("p", short_edge, long_edge),
            ("L", long_edge, short_edge),
        ):
            # Horizontal rows (row spans wider face dimension):
            candidates.append((abs(face_aspect - (N * along) / (R * cross)), priority[orient], orient))
            # Vertical rows (rows stack horizontally):
            candidates.append((abs(face_aspect - (R * cross) / (N * along)), priority[orient], orient))
        candidates.sort()
        f.orient_override = candidates[0][2]


def panel_color_mask(img_bgr: np.ndarray) -> np.ndarray:
    """Mask saturated panel-grid colors. Panels are drawn in saturated hues
    (blue, cyan, green, magenta); roof outlines are black/grey, setbacks orange.

    We keep strongly-saturated, non-orange pixels. Orange hue in OpenCV HSV is
    ~10-25; we exclude that band.
    """
    hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    saturated = s > 90  # colored, not greyscale roof lines
    bright = v > 60
    not_orange = ~((h >= 8) & (h <= 28))  # exclude orange setback hatching
    mask = (saturated & bright & not_orange).astype(np.uint8) * 255
    return mask


def _normalize_angle(angle: float) -> float:
    """Fold a minAreaRect angle into [-45, 45] so tilt is consistent regardless
    of which edge OpenCV calls 'width'."""
    a = ((angle + 45.0) % 90.0) - 45.0
    return a


def detect_panels(
    img_bgr: np.ndarray,
    min_area_frac: float = 0.0008,
    max_area_frac: float = 0.05,
    aspect_range: tuple[float, float] = (0.35, 2.8),
) -> list[Panel]:
    """Detect panel cells as enclosed regions inside the colored grid.

    Uses minAreaRect so tilted (perspective) panels are measured by their true
    rotated dimensions, and the rotation angle is captured for tilt correction.
    """
    H, W = img_bgr.shape[:2]
    page_area = H * W
    mask = panel_color_mask(img_bgr)
    # Close gaps in grid lines so each cell is fully enclosed
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    closed = cv2.dilate(mask, kernel, iterations=2)
    # Enclosed cells = white holes in the grid. connectedComponents labels each
    # disconnected white region (works even when cells nest inside the page
    # background, which RETR_EXTERNAL contours would drop as holes).
    inv = cv2.bitwise_not(closed)
    n, labels, stats, centroids = cv2.connectedComponentsWithStats(inv, connectivity=4)

    max_aspect = aspect_range[1] / min(aspect_range)  # square-to-N:1 either orientation
    panels: list[Panel] = []
    for i in range(1, n):  # skip label 0
        x, y, w, h, area = stats[i]
        touches_border = x <= 1 or y <= 1 or (x + w) >= W - 1 or (y + h) >= H - 1
        if touches_border:
            continue
        if area < page_area * min_area_frac or area > page_area * max_area_frac:
            continue
        # Rotated rect from the component's pixels (captures tilt)
        ys, xs = np.where(labels == i)
        pts = np.column_stack([xs, ys]).astype(np.float32)
        (cx, cy), (rw, rh), angle = cv2.minAreaRect(pts)
        if rw < 1 or rh < 1:
            continue
        if max(rw, rh) / min(rw, rh) > max_aspect:
            continue
        # fill ratio: a real cell fills most of its rotated bbox
        if area < 0.5 * rw * rh:
            continue
        panels.append(Panel(x=cx, y=cy, w=float(rw), h=float(rh), angle=_normalize_angle(angle)))
    return panels


def cluster_faces(panels: list[Panel], gap_mult: float = 1.6) -> list[Face]:
    """Group panels into roof faces by spatial proximity (single-linkage on a
    distance threshold scaled to the median panel size)."""
    if not panels:
        return []
    med_w = float(np.median([p.w for p in panels]))
    med_h = float(np.median([p.h for p in panels]))
    thresh = gap_mult * max(med_w, med_h)

    parent = list(range(len(panels)))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for i in range(len(panels)):
        for j in range(i + 1, len(panels)):
            dx = abs(panels[i].x - panels[j].x)
            dy = abs(panels[i].y - panels[j].y)
            if dx <= thresh and dy <= thresh:
                union(i, j)

    groups: dict[int, list[Panel]] = {}
    for idx, p in enumerate(panels):
        groups.setdefault(find(idx), []).append(p)

    faces = [Face(panels=g) for g in groups.values()]
    for f in faces:
        f.rows = cluster_rows(f.panels)
    # Sort faces top-to-bottom, left-to-right
    faces.sort(key=lambda f: (min(p.y for p in f.panels), min(p.x for p in f.panels)))
    return faces


def _band(panels: list[Panel], band_coord: dict, along_coord: dict, tol: float) -> list[list[Panel]]:
    """Group panels into bands of near-constant band_coord, each band sorted by along_coord."""
    remaining = sorted(panels, key=lambda p: band_coord[id(p)])
    bands: list[list[Panel]] = []
    while remaining:
        seed = remaining.pop(0)
        band = [seed]
        keep = []
        for p in remaining:
            if abs(band_coord[id(p)] - band_coord[id(seed)]) <= tol:
                band.append(p)
            else:
                keep.append(p)
        remaining = keep
        band.sort(key=lambda p: along_coord[id(p)])
        bands.append(band)
    bands.sort(key=lambda b: min(band_coord[id(p)] for p in b))
    return bands


def _adjacency_score(rows: list[list[Panel]], along_coord: dict, along_size: dict) -> int:
    """Count within-row panel pairs that are 'touching' (gap along the row < ~1.5x
    panel along-row size). The correct row axis packs panels side-by-side and
    maximizes this; the wrong axis leaves big gaps between grouped panels."""
    score = 0
    for row in rows:
        for a, b in zip(row, row[1:]):
            gap = along_coord[id(b)] - along_coord[id(a)]
            pitch = 0.5 * (along_size[id(a)] + along_size[id(b)])
            if gap <= pitch * 1.5:
                score += 1
    return score


def cluster_rows(panels: list[Panel]) -> list[list[Panel]]:
    """Within a single face, cluster panels into rows — tilt-corrected AND with
    automatic row-axis detection (handles hip-roof faces whose rows run along a
    different axis than a neighboring face).

    1. Rotate centroids by -(median panel edge angle) to straighten the grid.
    2. Try banding along BOTH axes (rows separated by rotated-y, or by rotated-x).
    3. Pick the axis whose rows pack panels adjacently — real rows touch; the
       wrong axis groups non-adjacent panels with big gaps.
    """
    if not panels:
        return []
    if len(panels) == 1:
        return [list(panels)]

    tilt = float(np.median([p.angle for p in panels]))
    theta = -np.radians(tilt)
    cos_t, sin_t = np.cos(theta), np.sin(theta)
    cx0 = float(np.mean([p.x for p in panels]))
    cy0 = float(np.mean([p.y for p in panels]))

    rx = {id(p): (p.x - cx0) * cos_t - (p.y - cy0) * sin_t for p in panels}
    ry = {id(p): (p.x - cx0) * sin_t + (p.y - cy0) * cos_t for p in panels}
    # Panel extent along each rotated axis: a panel's long edge lies along rx when
    # landscape, along ry when portrait (after straightening).
    size_x = {id(p): (max(p.w, p.h) if p.w >= p.h else min(p.w, p.h)) for p in panels}
    size_y = {id(p): (min(p.w, p.h) if p.w >= p.h else max(p.w, p.h)) for p in panels}

    short = float(np.median([min(p.w, p.h) for p in panels]))
    tol = short * 0.6

    rows_a = _band(panels, ry, rx, tol)            # horizontal rows
    score_a = _adjacency_score(rows_a, rx, size_x)
    rows_b = _band(panels, rx, ry, tol)            # vertical rows
    score_b = _adjacency_score(rows_b, ry, size_y)

    return rows_a if score_a >= score_b else rows_b


def analyze(
    image_path: Path,
    debug: bool = False,
    panel_length_in: float | None = None,
    panel_width_in: float | None = None,
) -> dict:
    img = cv2.imread(str(image_path))
    if img is None:
        return {"ok": False, "error": f"could not read {image_path}"}
    panels = detect_panels(img)
    faces = cluster_faces(panels)
    if panel_length_in and panel_width_in:
        apply_orientation_crosscheck(faces, panel_length_in, panel_width_in)
    total_rows = sum(len(f.rows) for f in faces)
    result = {
        "ok": True,
        "image": image_path.name,
        "panels_total": len(panels),
        "faces": len(faces),
        "rows_total": total_rows,
        "face_breakdown": [
            {
                "panels": len(f.panels),
                "rows": [
                    f"{len(row)}{f.orient_override or row[0].orientation}" for row in f.rows
                ],
            }
            for f in faces
        ],
    }
    if debug:
        dbg = img.copy()
        for p in panels:
            cv2.rectangle(
                dbg,
                (int(p.x - p.w / 2), int(p.y - p.h / 2)),
                (int(p.x + p.w / 2), int(p.y + p.h / 2)),
                (0, 0, 255),
                3,
            )
        out = image_path.with_name(image_path.stem + "_cvdebug.png")
        cv2.imwrite(str(out), dbg)
        result["debug_image"] = str(out)
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("image", type=Path)
    ap.add_argument("--debug", action="store_true", help="write a *_cvdebug.png with detected panels boxed")
    ap.add_argument("--panel-length-in", type=float, default=None, help="Panel long-edge inches (for orientation cross-check)")
    ap.add_argument("--panel-width-in", type=float, default=None, help="Panel short-edge inches (for orientation cross-check)")
    args = ap.parse_args(argv)
    res = analyze(args.image, debug=args.debug, panel_length_in=args.panel_length_in, panel_width_in=args.panel_width_in)
    if not res.get("ok"):
        print(f"ERROR: {res.get('error')}", file=sys.stderr)
        return 1
    print(f"{res['image']}: {res['panels_total']} panels, {res['faces']} faces, {res['rows_total']} rows")
    for i, f in enumerate(res["face_breakdown"], 1):
        print(f"  face {i}: {f['panels']} panels -> rows {f['rows']}")
    if "debug_image" in res:
        print(f"debug -> {Path(res['debug_image']).name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
