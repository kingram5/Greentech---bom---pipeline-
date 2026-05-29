"""OpenCV-based per-face deskewing for planset layout pages.

The plan:
  1. Render the layout page at high DPI.
  2. Find candidate panel-array regions via classical CV (contours +
     morphology) — robust to vector-vs-raster panel rendering styles because
     we work on the rasterized page.
  3. For each region, compute a rotation angle via cv2.minAreaRect on the
     contour. That angle is the roof face's rotation in page coordinates.
  4. Crop each region with padding, then rotate it to axis-aligned.
  5. Hand the deskewed crops to the VLM as a series of small per-face images.
     The VLM no longer has to "mentally derotate" — the rotation problem is
     removed at the pixel level.

This complements (does not replace) vlm_layout.py. It's used as a higher-
quality pre-processor BEFORE the count pass when classical CV can find the
arrays. When CV can't isolate the faces (very sparse arrays, single panel,
heavy decoration noise), we fall back to the existing whole-page VLM call.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import pdfplumber
import pypdfium2 as pdfium

# Render scale for the source page (same as count-pass).
RENDER_SCALE = 4.17  # ~300 dpi


def _text_bboxes_in_image_coords(pdf_path: Path, layout_page: int,
                                 scale: float) -> list[tuple[int, int, int, int]]:
    """Return all text-bearing bounding boxes on the layout page in IMAGE pixel
    coordinates (scaled to match a `_render_page` output at the same scale).

    Used to mask title blocks, dimension labels, legends, and notes before CV
    contour detection — title-block text characters look exactly like panel
    rectangles to the panel-aspect filter and dominate the result otherwise.
    """
    bboxes: list[tuple[int, int, int, int]] = []
    try:
        with pdfplumber.open(str(pdf_path)) as pdf:
            if layout_page < 1 or layout_page > len(pdf.pages):
                return []
            page = pdf.pages[layout_page - 1]
            # pdfplumber returns chars in PDF user-space units (1pt = 1/72in).
            # pypdfium2 renders at `scale * 72 dpi` effectively, so pixel = pt × scale.
            for word in page.extract_words():
                x0 = int(word["x0"] * scale)
                y0 = int(word["top"] * scale)
                x1 = int(word["x1"] * scale)
                y1 = int(word["bottom"] * scale)
                if x1 > x0 and y1 > y0:
                    bboxes.append((x0, y0, x1 - x0, y1 - y0))
    except Exception:  # noqa: BLE001 — opportunistic
        pass
    return bboxes


def _mask_text_regions(image: np.ndarray, bboxes: list[tuple[int, int, int, int]],
                       pad: int = 4) -> np.ndarray:
    """Fill each text bbox with white (255). Modifies + returns a copy."""
    out = image.copy()
    h, w = out.shape[:2]
    for x, y, bw, bh in bboxes:
        x0 = max(0, x - pad)
        y0 = max(0, y - pad)
        x1 = min(w, x + bw + pad)
        y1 = min(h, y + bh + pad)
        out[y0:y1, x0:x1] = 255
    return out


@dataclass(slots=True)
class FaceCrop:
    face_id: str
    image: np.ndarray         # the rotated, axis-aligned crop (BGR)
    rotation_deg: float       # the rotation applied to deskew (CCW positive)
    source_bbox: tuple[int, int, int, int]  # (x, y, w, h) in source-page coords
    panel_count_estimate: int  # rough count from CV — a sanity check, not authoritative


def _render_page(pdf_path: Path, page_num: int, scale: float = RENDER_SCALE) -> np.ndarray:
    """Render a single PDF page to a BGR numpy array for OpenCV."""
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        page = pdf[page_num - 1]
        pil = page.render(scale=scale).to_pil()
    finally:
        pdf.close()
    rgb = np.array(pil.convert("RGB"))
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def _find_panel_candidates(gray: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Find individual panel-sized rectangles on the page.

    Strategy: threshold → find inner contours (TREE mode) → keep rectangle-like
    shapes whose size is roughly one panel (not too big = not title block,
    not too small = not dimension marker). Returns (x, y, w, h) bboxes.
    """
    bin_img = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV,
        blockSize=31, C=15,
    )
    contours, hierarchy = cv2.findContours(
        bin_img, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE
    )
    h, w = gray.shape[:2]
    # Panel size sanity: at 300 DPI a real panel is ~280×190 pixels (portrait).
    # Accept a wide band to catch both orientations and small drawings.
    min_dim, max_dim = 30, 600
    candidates: list[tuple[int, int, int, int]] = []
    for c in contours:
        x, y, cw, ch = cv2.boundingRect(c)
        if cw < min_dim or ch < min_dim:
            continue
        if cw > max_dim or ch > max_dim:
            continue
        ar = max(cw, ch) / max(min(cw, ch), 1)
        if ar < 1.10 or ar > 1.90:  # panel aspect ~1.52, allow margin
            continue
        # Use bbox area vs contour area as a rectangularity filter — real
        # panels are mostly solid rectangles in the binary mask.
        contour_area = cv2.contourArea(c)
        bbox_area = cw * ch
        if bbox_area == 0 or contour_area / bbox_area < 0.30:
            continue
        candidates.append((x, y, cw, ch))
    return candidates


def _cluster_panels(panels: list[tuple[int, int, int, int]]) -> list[list[tuple[int, int, int, int]]]:
    """Union-find adjacent panels into face clusters. Panels are adjacent if
    they're within ~1.5x panel pitch in both axes."""
    if not panels:
        return []
    avg_dim = sum(max(w, h) for _, _, w, h in panels) / len(panels)
    threshold = avg_dim * 1.5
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

    centers = [(x + w / 2, y + h / 2) for x, y, w, h in panels]
    for i in range(n):
        for j in range(i + 1, n):
            dx = abs(centers[i][0] - centers[j][0])
            dy = abs(centers[i][1] - centers[j][1])
            if dx < threshold and dy < threshold:
                union(i, j)
    groups: dict[int, list[tuple[int, int, int, int]]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(panels[i])
    # Keep clusters with ≥3 panels (true arrays); drop singletons + pairs as noise.
    return [c for c in groups.values() if len(c) >= 3]


def _bbox_of_panels(cluster: list[tuple[int, int, int, int]]) -> tuple[int, int, int, int]:
    xs = [x for x, _, _, _ in cluster] + [x + w for x, _, w, _ in cluster]
    ys = [y for _, y, _, _ in cluster] + [y + h for _, y, _, h in cluster]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def _grid_angle(cluster: list[tuple[int, int, int, int]]) -> float:
    """Estimate the cluster's rotation angle in degrees [-90, 90).

    Uses PCA on panel centers: the major axis of variance is the row axis.
    """
    centers = np.array([[x + w / 2, y + h / 2] for x, y, w, h in cluster],
                       dtype=np.float32)
    if len(centers) < 2:
        return 0.0
    mean = centers.mean(axis=0)
    centered = centers - mean
    cov = np.cov(centered, rowvar=False)
    eigvals, eigvecs = np.linalg.eigh(cov)
    # Principal axis = eigenvector with largest eigenvalue.
    major = eigvecs[:, np.argmax(eigvals)]
    angle = math.degrees(math.atan2(major[1], major[0]))
    # Normalise to [-90, 90): we don't care about direction, only line angle.
    if angle >= 90:
        angle -= 180
    if angle < -90:
        angle += 180
    return angle


def _rotate_crop_at(image: np.ndarray, bbox: tuple[int, int, int, int],
                    angle_deg: float, padding: int = 80
                    ) -> tuple[np.ndarray, float, tuple[int, int, int, int]]:
    """Crop the bbox with padding then rotate by -angle_deg to axis-align it."""
    x, y, cw, ch = bbox
    h, w = image.shape[:2]
    x0 = max(0, int(x - padding))
    y0 = max(0, int(y - padding))
    x1 = min(w, int(x + cw + padding))
    y1 = min(h, int(y + ch + padding))
    crop = image[y0:y1, x0:x1].copy()
    ch_c, cw_c = crop.shape[:2]
    M = cv2.getRotationMatrix2D((cw_c / 2, ch_c / 2), -angle_deg, 1.0)
    abs_cos = abs(M[0, 0]); abs_sin = abs(M[0, 1])
    new_w = int(ch_c * abs_sin + cw_c * abs_cos)
    new_h = int(ch_c * abs_cos + cw_c * abs_sin)
    M[0, 2] += (new_w / 2) - (cw_c / 2)
    M[1, 2] += (new_h / 2) - (ch_c / 2)
    rotated = cv2.warpAffine(crop, M, (new_w, new_h),
                             flags=cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_CONSTANT,
                             borderValue=(255, 255, 255))
    return rotated, float(angle_deg), (x0, y0, x1 - x0, y1 - y0)


def _estimate_panel_count(crop: np.ndarray) -> int:
    """Rough panel count via connected-component analysis. NOT authoritative —
    just a sanity check the orchestrator can compare against text count."""
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    bin_img = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV,
        blockSize=21, C=10,
    )
    # Erode slightly to break weakly-connected panels apart.
    k = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    eroded = cv2.erode(bin_img, k, iterations=1)
    n_labels, _, stats, _ = cv2.connectedComponentsWithStats(eroded, connectivity=8)
    # Drop background label and tiny noise.
    h, w = crop.shape[:2]
    crop_area = h * w
    panel_areas = [
        stats[i, cv2.CC_STAT_AREA]
        for i in range(1, n_labels)
        if 0.001 * crop_area < stats[i, cv2.CC_STAT_AREA] < 0.05 * crop_area
    ]
    return len(panel_areas)


def deskew_faces(pdf_path: str | Path, layout_page: int,
                 out_dir: str | Path) -> list[FaceCrop]:
    """Detect panel-array regions on the layout page, deskew each one to
    axis-aligned, and write the resulting crops to out_dir.

    Returns a list of FaceCrop records (one per detected face) ordered by
    descending panel count. Empty list when CV can't find any plausible array.
    """
    pdf_path = Path(pdf_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    page_bgr = _render_page(pdf_path, layout_page)
    # Pre-mask all text regions so title blocks / labels / dimensions don't
    # show up as panel-shaped contours.
    text_bboxes = _text_bboxes_in_image_coords(pdf_path, layout_page, RENDER_SCALE)
    page_masked = _mask_text_regions(page_bgr, text_bboxes)
    gray = cv2.cvtColor(page_masked, cv2.COLOR_BGR2GRAY)
    panels = _find_panel_candidates(gray)
    if not panels:
        return []
    clusters = _cluster_panels(panels)
    if not clusters:
        return []
    clusters.sort(key=len, reverse=True)

    results: list[FaceCrop] = []
    for idx, cluster in enumerate(clusters, start=1):
        bbox = _bbox_of_panels(cluster)
        angle = _grid_angle(cluster)
        try:
            rotated, angle_applied, src_bbox = _rotate_crop_at(page_bgr, bbox, angle)
        except Exception:  # noqa: BLE001 — opportunistic
            continue
        out_path = out_dir / f"face_R{idx}_deskew.png"
        cv2.imwrite(str(out_path), rotated)
        results.append(FaceCrop(
            face_id=f"R{idx}",
            image=rotated,
            rotation_deg=angle_applied,
            source_bbox=src_bbox,
            panel_count_estimate=len(cluster),
        ))
    return results
