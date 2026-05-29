"""Render the roof-plan area of a planset PDF at high DPI, cropped to just the
panel cluster. Removes title-block/legend noise and dodges the timeout that
hits when rasterizing whole 11x17 sheets at 300+ DPI.

Pipeline:
1. Locate the layout page + panel rects via detect_panel_gaps.find_panel_cluster.
2. Compute the bbox enclosing the panel cluster + a margin (default 36 pt = 0.5").
3. Crop the page with page.within_bbox(bbox), rasterize at --dpi (default 300).
4. Cache: skip if the output PNG already exists (unless --force).

Usage:
    PYTHONPATH=src python scripts/render_roof_crop.py "1115803 PLANSET.pdf"
    PYTHONPATH=src python scripts/render_roof_crop.py --batch
    PYTHONPATH=src python scripts/render_roof_crop.py --inbox  # all *Planset*.pdf in telegram-files
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import pdfplumber

from detect_panel_gaps import (
    AI_PROJECT_DIR,
    PLANSETS_AND_BOMS_DIR,
    PanelRect,
    find_layout_page_by_text,
    find_panel_cluster,
)

INBOX_DIR = Path(r"C:\Answer\inbox\telegram-files")

DEFAULT_DPI = 300
DEFAULT_MARGIN_PT = 36.0  # 0.5 inch padding around the cluster

_SLUG_STRIP = re.compile(r"[^a-z0-9]+")


def _slug(name: str) -> str:
    """Lowercase-alphanum-only slug used for the output filename stem."""
    base = Path(name).stem.lower()
    return _SLUG_STRIP.sub("_", base).strip("_")


def _cluster_bbox(panels: list[PanelRect], margin_pt: float) -> tuple[float, float, float, float]:
    """Tight bbox around the panel cluster, padded by margin_pt on each side."""
    x0 = min(p.x0 for p in panels) - margin_pt
    x1 = max(p.x1 for p in panels) + margin_pt
    y0 = min(p.y0 for p in panels) - margin_pt
    y1 = max(p.y1 for p in panels) + margin_pt
    return (x0, y0, x1, y1)


def render(
    pdf_path: Path,
    out_dir: Path,
    dpi: int = DEFAULT_DPI,
    margin_pt: float = DEFAULT_MARGIN_PT,
    force: bool = False,
    suffix: str = "_roof_hires",
) -> dict:
    """Render one planset. Returns metadata dict (no exception on miss)."""
    result: dict = {"pdf": pdf_path.name, "ok": False}
    out_path = out_dir / f"{_slug(pdf_path.name)}{suffix}.png"

    if out_path.exists() and not force:
        result.update(ok=True, skipped=True, output=str(out_path))
        return result

    found = find_panel_cluster(pdf_path)
    if found:
        page_idx, (panel_w_pt, panel_h_pt), panels = found
        bbox = _cluster_bbox(panels, margin_pt)
        with pdfplumber.open(pdf_path) as pdf:
            page = pdf.pages[page_idx]
            # Clamp bbox to page extents so within_bbox doesn't reject negative coords.
            bx0 = max(0.0, bbox[0])
            by0 = max(0.0, bbox[1])
            bx1 = min(page.width, bbox[2])
            by1 = min(page.height, bbox[3])
            cropped = page.within_bbox((bx0, by0, bx1, by1))
            img = cropped.to_image(resolution=dpi)
            img.save(out_path)
        result.update(
            ok=True,
            skipped=False,
            output=str(out_path),
            mode="cluster",
            layout_page=page_idx + 1,
            panels=len(panels),
            panel_dim_pt=(round(panel_w_pt, 2), round(panel_h_pt, 2)),
            crop_pt=(round(bx0, 1), round(by0, 1), round(bx1, 1), round(by1, 1)),
            dpi=dpi,
        )
        return result

    # No vector panel cluster found — likely a raster site plan. Fall back to
    # rendering the page whose text matches a positive layout keyword.
    page_idx = find_layout_page_by_text(pdf_path)
    if page_idx is None:
        result["error"] = "no panel cluster and no layout keyword in page text"
        return result
    with pdfplumber.open(pdf_path) as pdf:
        page = pdf.pages[page_idx]
        img = page.to_image(resolution=dpi)
        img.save(out_path)
    result.update(
        ok=True,
        skipped=False,
        output=str(out_path),
        mode="raster_fallback",
        layout_page=page_idx + 1,
        panels=None,
        dpi=dpi,
    )
    return result


def _collect_targets(args: argparse.Namespace) -> list[Path]:
    targets: list[Path] = []
    if args.batch:
        for d in (AI_PROJECT_DIR, PLANSETS_AND_BOMS_DIR):
            if d.exists():
                targets.extend(sorted(p for p in d.iterdir() if p.suffix.lower() == ".pdf" and "planset" in p.stem.lower()))
    if args.inbox:
        if INBOX_DIR.exists():
            targets.extend(sorted(p for p in INBOX_DIR.iterdir() if p.suffix.lower() == ".pdf" and "planset" in p.stem.lower()))
    for raw in args.paths or []:
        p = Path(raw)
        if not p.is_absolute():
            for d in (INBOX_DIR, AI_PROJECT_DIR, PLANSETS_AND_BOMS_DIR):
                if (d / p).exists():
                    p = d / p
                    break
        targets.append(p)
    # Deduplicate, preserve order
    seen: set[Path] = set()
    unique: list[Path] = []
    for t in targets:
        if t not in seen:
            seen.add(t)
            unique.append(t)
    return unique


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", help="One or more PDF paths/filenames")
    parser.add_argument("--batch", action="store_true", help="Include all *Planset*.pdf under the Ai project + Plansets and BOMs Box dirs")
    parser.add_argument("--inbox", action="store_true", help="Include all *Planset*.pdf in C:\\Answer\\inbox\\telegram-files")
    parser.add_argument("--out-dir", type=Path, default=INBOX_DIR, help="Where to write the cropped PNGs (default: telegram-files inbox)")
    parser.add_argument("--dpi", type=int, default=DEFAULT_DPI)
    parser.add_argument("--margin-pt", type=float, default=DEFAULT_MARGIN_PT)
    parser.add_argument("--force", action="store_true", help="Re-render even if the output PNG already exists")
    args = parser.parse_args(argv)

    targets = _collect_targets(args)
    if not targets:
        parser.error("provide path(s), --batch, or --inbox")

    args.out_dir.mkdir(parents=True, exist_ok=True)

    print(f"{'PDF':<40} {'page':>5} {'panels':>7} {'dpi':>5} status")
    print("-" * 90)
    for pdf in targets:
        if not pdf.exists():
            print(f"{pdf.name:<40} MISSING: {pdf}")
            continue
        try:
            res = render(pdf, args.out_dir, dpi=args.dpi, margin_pt=args.margin_pt, force=args.force)
        except Exception as exc:  # surface the failure but keep going
            print(f"{pdf.name:<40} ERROR: {type(exc).__name__}: {exc}")
            continue
        if not res.get("ok"):
            print(f"{pdf.name:<40} ERROR: {res.get('error')}")
            continue
        status = "cached" if res.get("skipped") else f"wrote -> {Path(res['output']).name}"
        mode = res.get("mode", "?")
        page = res.get("layout_page", "-")
        panels = res.get("panels")
        panels_str = str(panels) if panels is not None else "raster"
        dpi = res.get("dpi", "-")
        print(f"{pdf.name:<40} {str(page):>5} {panels_str:>7} {str(dpi):>5} [{mode}] {status}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
