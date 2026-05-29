"""Detect panel-row gaps > 1ft from vector-PDF plansets.

Approach:
1. Open the planset PDF. For each page, cluster rectangles by (width, height) rounded to 0.1 pt.
2. The "layout page" is the page with the largest panel-shaped cluster (>= 4 rects,
   aspect ratio in [0.55, 0.85] either orientation, total count consistent with module count).
3. Within that page, take the dominant cluster and treat each rect as a panel.
4. Cluster panels by y-center (tolerance = panel_height / 2) -> rows.
5. Sort each row by x; compute gap = next.x0 - prev.x1 for adjacent panels.
6. Scale: PDF pt -> inches via panel_dim_pt / panel_dim_in. 1 ft = 12 in.
7. Count gaps > 12 in per row. Sum across rows = q_seal count.

Usage:
    PYTHONPATH=src python scripts/detect_panel_gaps.py "Alexe Perez Planset.pdf"
    PYTHONPATH=src python scripts/detect_panel_gaps.py --batch    # run all in Ai project/
"""
from __future__ import annotations

import argparse
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pdfplumber


AI_PROJECT_DIR = Path(r"C:\Users\kylei\Box\000 - DFW Customers\Kyle Ingram\Ai project")
PLANSETS_AND_BOMS_DIR = Path(r"C:\Users\kylei\Box\000 - DFW Customers\Kyle Ingram\Plansets and BOMs")


@dataclass(frozen=True)
class PanelRect:
    page: int
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0


MIN_PANEL_PT = 15.0  # below this, the rect is too small to be a panel drawing

# Page-text scoring. Pages with a positive keyword are strongly preferred.
# Pages with a negative keyword (and NO positive keyword) are hard-rejected:
# this is the signal that we landed on a stringing/wiring/legend page.
POS_LAYOUT_KEYWORDS = (
    "PV ARRAY LAYOUT",
    "ARRAY LAYOUT",
    "ROOF LAYOUT",
    "ROOF PLAN",
    "SITE PLAN",
    "PANEL LAYOUT",
    "MODULE LAYOUT",
    "PV LAYOUT",
    "SHADING ANALYSIS",
)
NEG_LAYOUT_KEYWORDS = (
    "STRINGING DIAGRAM",
    "STRING DIAGRAM",
    "WIRING DIAGRAM",
    "ELECTRICAL DIAGRAM",
    "ONE-LINE",
    "ONE LINE",
    "STRING #",
    # "Typical" pages show generic gable/hip diagrams + mounting notes, not the
    # actual array — they fooled the cluster detector (1230224 grabbed p6 over p3).
    "TYPICAL ROOF PLAN",
    "TYPICAL GABLE",
    "TYPICAL HIP",
    "MOUNTING NOTES",
)


def _is_panel_shape(w: float, h: float) -> bool:
    """Aspect ratio between 0.55 and 0.85, both edges >= MIN_PANEL_PT."""
    if w < MIN_PANEL_PT or h < MIN_PANEL_PT:
        return False
    ratio = min(w, h) / max(w, h)
    return 0.55 <= ratio <= 0.85


def _score_page_text(page) -> int:
    """+1 if page mentions a layout keyword and no negative; -1 if negative only; 0 otherwise.

    Site plan + stringing both on the same page (e.g. SITE PLAN + STRING #) → 0, neutral.
    The cluster-count tiebreak then picks between candidate pages.
    """
    text = (page.extract_text() or "").upper()
    has_pos = any(kw in text for kw in POS_LAYOUT_KEYWORDS)
    has_neg = any(kw in text for kw in NEG_LAYOUT_KEYWORDS)
    # Negatives dominate: stringing/wiring/typical/mounting-notes pages are
    # definitively NOT the array layout, even if they also mention "ROOF PLAN".
    # (1230224 p6 = "PV MODULE MOUNTING NOTES" + "ROOF PLAN" was scoring 0 and
    # winning the cluster pick over the real layout on p3.)
    if has_neg:
        return -1
    if has_pos:
        return 1
    return 0


def _cluster_is_legend_stack(rects: list[PanelRect]) -> bool:
    """Detect vertical-stack clusters that are legend icons, not array panels.

    Real array panels span both X and Y meaningfully. A vertical stack of
    identical legend icons has near-zero X span relative to Y span.
    """
    if len(rects) < 2:
        return False
    xs = [r.x0 for r in rects]
    ys = [r.y0 for r in rects]
    x_span = max(xs) - min(xs)
    y_span = max(ys) - min(ys)
    if y_span <= 0:
        return False
    return x_span / y_span < 0.1


def find_panel_cluster(pdf_path: Path) -> tuple[int, tuple[float, float], list[PanelRect]] | None:
    """Return (page_index, (panel_w_pt, panel_h_pt), panel_rects) or None if no candidate found.

    Selection logic:
      1. Reject pages where text matches a stringing/wiring keyword but no
         positive layout keyword.
      2. Score = (page_text_score, cluster_count). Highest wins.
         Page text trumps count — a site-plan page with 20 panels beats a
         stringing-diagram page with 30.
      3. Within a page, merge clusters by (w,h) and also merge rotated pairs
         (w,h) ↔ (h,w) so portrait+landscape panels on the same site plan
         count together.
      4. Reject clusters that look like a vertical stack of legend icons.
    """
    best: tuple[int, tuple[float, float], list[PanelRect], tuple[int, int]] | None = None
    with pdfplumber.open(pdf_path) as pdf:
        for i, page in enumerate(pdf.pages):
            text_score = _score_page_text(page)
            if text_score < 0:
                continue  # hard-reject stringing/wiring-only pages
            # Bucket rects by rounded (w,h)
            clusters: dict[tuple[float, float], list[PanelRect]] = {}
            for r in page.rects:
                w = round(r["width"], 1)
                h = round(r["height"], 1)
                if not _is_panel_shape(w, h):
                    continue
                clusters.setdefault((w, h), []).append(
                    PanelRect(i, r["x0"], r["top"], r["x1"], r["bottom"])
                )
            # Merge near-duplicates (rounding wobble) AND rotated pairs (w,h)↔(h,w)
            merged: dict[tuple[float, float], list[PanelRect]] = {}
            for (w, h), rects in clusters.items():
                placed_key = None
                for (mw, mh) in list(merged.keys()):
                    near_same = abs(w - mw) < 0.3 and abs(h - mh) < 0.3
                    near_rot = abs(w - mh) < 0.3 and abs(h - mw) < 0.3
                    if near_same or near_rot:
                        placed_key = (mw, mh)
                        break
                if placed_key is not None:
                    merged[placed_key].extend(rects)
                else:
                    merged[(w, h)] = list(rects)
            # Pick the biggest remaining cluster (count only — bigger drawings on
            # mounting diagrams shouldn't win over the actual site plan).
            for (w, h), rects in merged.items():
                if len(rects) < 4:
                    continue
                if _cluster_is_legend_stack(rects):
                    continue
                key = (text_score, len(rects))
                if best is None or key > best[3]:
                    best = (i, (w, h), rects, key)
    if best is None:
        return None
    return (best[0], best[1], best[2])


def find_layout_page_by_text(pdf_path: Path) -> int | None:
    """Fallback for raster-only PDFs.

    Eligibility: page has a positive layout keyword, no negative keyword, and
    is not a sheet-index page (cover sheets list every drawing's title in
    their sheet index, which trips the keyword match).

    Among eligible pages, pick the most drawing-heavy one by (lines + curves)
    count — the actual roof-plan page has many dimension lines and panel
    outlines; cover letters and index pages are mostly text.
    """
    best: tuple[int, int] | None = None  # (page_idx, drawing_density)
    with pdfplumber.open(pdf_path) as pdf:
        for i, page in enumerate(pdf.pages):
            if _score_page_text(page) <= 0:
                continue
            text = (page.extract_text() or "").upper()
            if "SHEET INDEX" in text:
                continue
            density = len(page.lines) + len(page.curves)
            if best is None or density > best[1]:
                best = (i, density)
    return best[0] if best else None


def cluster_into_rows(panels: list[PanelRect], row_tolerance: float) -> list[list[PanelRect]]:
    """Group panels into rows by y-center. Returns rows sorted top-to-bottom,
    each row sorted left-to-right by x."""
    remaining = sorted(panels, key=lambda p: p.cy)
    rows: list[list[PanelRect]] = []
    while remaining:
        seed = remaining.pop(0)
        row = [seed]
        keep: list[PanelRect] = []
        for p in remaining:
            if abs(p.cy - seed.cy) <= row_tolerance:
                row.append(p)
            else:
                keep.append(p)
        remaining = keep
        row.sort(key=lambda p: p.x0)
        rows.append(row)
    rows.sort(key=lambda r: r[0].cy)
    return rows


def count_gaps_over_threshold(row: list[PanelRect], min_gap_pt: float) -> int:
    """Count adjacent-panel gaps in this row that exceed min_gap_pt."""
    if len(row) < 2:
        return 0
    gaps = 0
    for prev, nxt in zip(row, row[1:]):
        gap = nxt.x0 - prev.x1
        if gap > min_gap_pt:
            gaps += 1
    return gaps


def analyze(pdf_path: Path, panel_actual_in: float | None = None) -> dict[str, Any]:
    """Analyze a planset PDF. Returns a structured result with row breakdown.

    panel_actual_in: known short-edge dimension in inches (e.g., 44.65 for LONGI 410W).
        If None, we assume the panel-pt width = 44.0 in actual (rough default).
    """
    result: dict[str, Any] = {"pdf": pdf_path.name, "ok": False}
    found = find_panel_cluster(pdf_path)
    if not found:
        result["error"] = "no panel-shaped cluster found"
        return result
    page_idx, (panel_w_pt, panel_h_pt), panels = found

    # Treat shorter dim as the panel "width" reference (portrait short edge, landscape short edge)
    short_pt = min(panel_w_pt, panel_h_pt)
    long_pt = max(panel_w_pt, panel_h_pt)
    actual_short_in = panel_actual_in if panel_actual_in else 44.0
    pt_per_in = short_pt / actual_short_in
    one_foot_pt = 12.0 * pt_per_in

    # Decide orientation from the rect's drawn dimensions
    sample = panels[0]
    is_portrait = sample.height > sample.width  # taller than wide on the PDF
    orientation = "portrait" if is_portrait else "landscape"

    # Row tolerance: half a panel height
    row_tol = panel_h_pt / 2.0 if is_portrait else panel_w_pt / 2.0
    rows = cluster_into_rows(panels, row_tol)

    row_details = []
    total_gaps = 0
    for r_idx, row in enumerate(rows, start=1):
        gaps_in_row = count_gaps_over_threshold(row, one_foot_pt)
        total_gaps += gaps_in_row
        per_pair: list[dict[str, Any]] = []
        for prev, nxt in zip(row, row[1:]):
            gap_pt = nxt.x0 - prev.x1
            per_pair.append({
                "gap_pt": round(gap_pt, 2),
                "gap_in": round(gap_pt / pt_per_in, 2),
                "over_1ft": gap_pt > one_foot_pt,
            })
        row_details.append({
            "row": r_idx,
            "panels": len(row),
            "gaps_over_1ft": gaps_in_row,
            "pairs": per_pair,
        })

    result.update({
        "ok": True,
        "layout_page": page_idx + 1,
        "panel_dim_pt": (round(panel_w_pt, 2), round(panel_h_pt, 2)),
        "orientation": orientation,
        "pt_per_in": round(pt_per_in, 4),
        "one_foot_pt": round(one_foot_pt, 2),
        "rows_detected": len(rows),
        "panels_total": sum(len(r) for r in rows),
        "row_layout": [len(r) for r in rows],
        "row_details": row_details,
        "q_seal_total": total_gaps,
    })
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", nargs="?", help="Path or filename of a planset PDF")
    parser.add_argument("--batch", action="store_true", help="Run all *Planset*.pdf in both standard dirs")
    parser.add_argument("--panel-in", type=float, default=None, help="Known panel short-edge inches (e.g., 44.65)")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    targets: list[Path] = []
    if args.batch:
        for d in (AI_PROJECT_DIR, PLANSETS_AND_BOMS_DIR):
            if d.exists():
                targets.extend(sorted(p for p in d.iterdir() if p.suffix.lower() == ".pdf" and "planset" in p.stem.lower()))
    elif args.path:
        p = Path(args.path)
        if not p.is_absolute():
            for d in (AI_PROJECT_DIR, PLANSETS_AND_BOMS_DIR):
                if (d / p).exists():
                    p = d / p
                    break
        targets = [p]
    else:
        parser.error("provide path or --batch")

    print(f"{'PDF':<60} {'page':>5} {'rows':>5} {'panels':>7} {'q_seal':>7} layout")
    print("-" * 100)
    for pdf in targets:
        res = analyze(pdf, panel_actual_in=args.panel_in)
        if not res.get("ok"):
            print(f"{pdf.name:<60} ERROR: {res.get('error')}")
            continue
        layout = "x".join(str(n) for n in res["row_layout"])
        print(f"{pdf.name:<60} {res['layout_page']:>5} {res['rows_detected']:>5} {res['panels_total']:>7} {res['q_seal_total']:>7} {layout}")
        if args.verbose:
            for row in res["row_details"]:
                pair_strs = [f"{p['gap_in']:.1f}in{'*' if p['over_1ft'] else ''}" for p in row["pairs"]]
                print(f"    row {row['row']}: {row['panels']} panels; gaps: {', '.join(pair_strs) if pair_strs else '(single panel)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
