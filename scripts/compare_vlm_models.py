"""A/B compare Sonnet 4.6 vs Haiku 4.5 for planset VLM layout extraction.

Runs both models on the same 5 plansets we just shipped through the pipeline and
prints a side-by-side comparison: total panels, faces, per-face row counts,
layout-page detection, latency. Helps decide whether Haiku is good enough or if
we need the hybrid (Haiku primary + Sonnet escalation) fallback.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        if key and key.strip() not in os.environ:
            os.environ[key.strip()] = val.strip().strip('"').strip("'")


_load_dotenv(PROJECT_ROOT / ".env")

from greentech_portal_automation.planset_extractor import extract_specs  # noqa: E402
from greentech_portal_automation.vlm_layout import extract_layout  # noqa: E402

PLANSETS = PROJECT_ROOT / "data/practice-plansets"
WORK = PROJECT_ROOT / "reports/planset-pipeline/ab-compare"

BATCH = [
    ("alvin-perkins", "alvin-perkins.pdf"),
    ("scott-design", "scott-design.pdf"),
    ("steven-doyle", "steven-doyle.pdf"),
    ("synthia-buice", "synthia-buice.pdf"),
    ("planset-unnamed", "planset-unnamed.pdf"),
]

SONNET = "claude-sonnet-4-6"
HAIKU = "claude-haiku-4-5-20251001"


def _rows_str(face_breakdown: list[dict] | None) -> str:
    if not face_breakdown:
        return "—"
    parts = []
    for face in face_breakdown:
        rows = face.get("rows") or []
        parts.append("+".join(rows) if rows else "·")
    return "  |  ".join(parts)


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []

    for slug, fname in BATCH:
        pdf_path = PLANSETS / fname
        specs = extract_specs(pdf_path)
        text_total = specs.panel_total_count or 0
        print(f"\n=== {slug} (text-extracted={text_total}) ===")

        for label, model, work_sub in (("SONNET", SONNET, "sonnet"), ("HAIKU", HAIKU, "haiku")):
            t0 = time.time()
            r = extract_layout(
                pdf_path,
                panels_expected=text_total,
                work_dir=WORK / work_sub / slug,
                model=model,
            )
            dt = time.time() - t0
            if not r.ok:
                print(f"  {label:6s}  FAILED  ({dt:.1f}s)  {r.error}")
                rows.append({"slug": slug, "model": label, "ok": False,
                             "text_total": text_total, "error": r.error, "secs": round(dt, 1)})
                continue
            rows.append({
                "slug": slug, "model": label, "ok": True,
                "text_total": text_total,
                "panels_total": r.panels_total,
                "layout_page": r.layout_page,
                "face_breakdown": r.face_breakdown,
                "secs": round(dt, 1),
            })
            faces = len(r.face_breakdown or [])
            print(f"  {label:6s}  panels={r.panels_total:3d}  faces={faces}  page={r.layout_page}  ({dt:.1f}s)")
            print(f"          rows: {_rows_str(r.face_breakdown)}")

    out_json = WORK / "results.json"
    out_json.write_text(json.dumps(rows, indent=2), encoding="utf-8")

    print("\n\n=== AGREEMENT MATRIX ===")
    print(f"{'planset':<18}{'text':>5}{'sonnet':>8}{'haiku':>7}{'match?':>10}")
    print("-" * 50)
    by_pair: dict[str, dict[str, dict]] = {}
    for r in rows:
        by_pair.setdefault(r["slug"], {})[r["model"]] = r
    for slug, both in by_pair.items():
        s = both.get("SONNET", {})
        h = both.get("HAIKU", {})
        t = s.get("text_total") or h.get("text_total") or 0
        s_n = s.get("panels_total", "—")
        h_n = h.get("panels_total", "—")
        match = "✓" if s_n == h_n else "✗"
        print(f"{slug:<18}{t:>5}{s_n:>8}{h_n:>7}{match:>10}")
    print(f"\nResults JSON: {out_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
