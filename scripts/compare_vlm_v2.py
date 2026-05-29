"""A/B compare Sonnet 4.6 vs Opus 4.7 against Kyle's ground truth.

Tests the upgraded 2-pass extractor (locate page → high-DPI count) with the
stronger counting prompt. Scores against Kyle's confirmed layouts for the 5
practice plansets.

Ground truth (from Kyle, 2026-05-28):
  alvin-perkins   : 13 panels  rows=[9p, 4p]
  scott-design    : 20 panels  rows=[5L, 15p]
  steven-doyle    : 29 panels  rows=[8p, 6p, 6p, 3p, 3p, 3p]
  synthia-buice   : 17 panels  rows=[3p, 3p, 3p, 4p, 4p]
  planset-unnamed : 30 panels  rows=[6p, 9p, 4p, 1L, 4p, 2p, 4L]
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

# Force UTF-8 stdout on Windows so unicode score glyphs render.
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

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
WORK = PROJECT_ROOT / "reports/planset-pipeline/ab-v2"

SONNET = "claude-sonnet-4-6"
OPUS = "claude-opus-4-7"

GROUND_TRUTH = {
    "alvin-perkins":   {"total": 13, "rows": ["9p", "4p"]},
    "scott-design":    {"total": 20, "rows": ["5L", "15p"]},
    "steven-doyle":    {"total": 29, "rows": ["8p", "6p", "6p", "3p", "3p", "3p"]},
    "synthia-buice":   {"total": 17, "rows": ["3p", "3p", "3p", "4p", "4p"]},
    "planset-unnamed": {"total": 30, "rows": ["6p", "9p", "4p", "1L", "4p", "2p", "4L"]},
}

BATCH = [
    ("alvin-perkins",   "alvin-perkins.pdf"),
    ("scott-design",    "scott-design.pdf"),
    ("steven-doyle",    "steven-doyle.pdf"),
    ("synthia-buice",   "synthia-buice.pdf"),
    ("planset-unnamed", "planset-unnamed.pdf"),
]


def _split_orientation(rows: list[str]) -> tuple[int, int]:
    """Sum portrait count + landscape count from row tags like '4p', '5L'."""
    p, L = 0, 0
    for tag in rows:
        digits = "".join(c for c in tag if c.isdigit())
        n = int(digits) if digits else 0
        if tag.lower().endswith("l"):
            L += n
        else:
            p += n
    return p, L


def _flatten_rows(face_breakdown: list[dict] | None) -> list[str]:
    out: list[str] = []
    for face in face_breakdown or []:
        out.extend(face.get("rows") or [])
    return out


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []

    for slug, fname in BATCH:
        pdf_path = PLANSETS / fname
        gt = GROUND_TRUTH[slug]
        gt_p, gt_L = _split_orientation(gt["rows"])
        specs = extract_specs(pdf_path)
        text_total = specs.panel_total_count or 0
        print(f"\n=== {slug} | text={text_total} | ground-truth={gt['total']} (p={gt_p}, L={gt_L}) ===")
        print(f"     ground-truth rows: {' + '.join(gt['rows'])}")

        # Opus 4.7 was meaningfully worse on V2 — Sonnet-only this round.
        for label, model, sub in (("SONNET", SONNET, "sonnet"),):
            t0 = time.time()
            r = extract_layout(
                pdf_path,
                panels_expected=text_total,
                work_dir=WORK / sub / slug,
                model=model,
            )
            dt = time.time() - t0
            if not r.ok:
                print(f"  {label:6s}  FAIL  ({dt:.1f}s)  {r.error}")
                results.append({"slug": slug, "model": label, "ok": False,
                                "error": r.error, "secs": round(dt, 1)})
                continue
            rows_flat = _flatten_rows(r.face_breakdown)
            v_p, v_L = _split_orientation(rows_flat)
            total_ok = r.panels_total == gt["total"]
            mix_ok = (v_p == gt_p and v_L == gt_L)
            grade = "✓" if total_ok and mix_ok else ("⚠" if total_ok else "✗")
            print(f"  {label:6s} {grade}  panels={r.panels_total:3d}  p={v_p:3d}  L={v_L:3d}  "
                  f"page={r.layout_page}  ({dt:.1f}s)")
            print(f"          rows: {' + '.join(rows_flat) if rows_flat else '—'}")
            results.append({
                "slug": slug, "model": label, "ok": True,
                "panels_total": r.panels_total, "p_total": v_p, "L_total": v_L,
                "layout_page": r.layout_page,
                "face_breakdown": r.face_breakdown,
                "rows_flat": rows_flat,
                "total_match": total_ok, "mix_match": mix_ok,
                "secs": round(dt, 1),
            })

    out_json = WORK / "results.json"
    out_json.write_text(json.dumps(results, indent=2), encoding="utf-8")

    print("\n\n=== SCOREBOARD ===")
    by_pair: dict[str, dict[str, dict]] = {}
    for r in results:
        by_pair.setdefault(r["slug"], {})[r["model"]] = r

    def _score(d: dict) -> str:
        if not d.get("ok"):
            return "FAIL"
        if d.get("total_match") and d.get("mix_match"):
            return "FULL"
        if d.get("total_match"):
            return "COUNT-only"
        return "MISS"

    print(f"{'planset':<18}{'sonnet':>14}{'opus':>14}")
    print("-" * 46)
    sonnet_pts = 0
    opus_pts = 0
    for slug, both in by_pair.items():
        s = both.get("SONNET", {})
        o = both.get("OPUS", {})
        sg, og = _score(s), _score(o)
        if sg == "FULL": sonnet_pts += 2
        elif sg == "COUNT-only": sonnet_pts += 1
        if og == "FULL": opus_pts += 2
        elif og == "COUNT-only": opus_pts += 1
        print(f"{slug:<18}{sg:>14}{og:>14}")
    print(f"\n{'':<18}{sonnet_pts:>14}{opus_pts:>14}  (max 10)")
    print(f"\nResults JSON: {out_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
