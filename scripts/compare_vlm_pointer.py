"""Score the VLM-pointed CV-deskew hybrid against Kyle's ground truth.

Same scoring rubric as compare_vlm_v2.py. Adds a head-to-head against the
current production V4 path so we can see whether the hybrid is a step up.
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
        k, _, v = line.partition("=")
        if k and k.strip() not in os.environ:
            os.environ[k.strip()] = v.strip().strip('"').strip("'")


_load_dotenv(PROJECT_ROOT / ".env")

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

from greentech_portal_automation.planset_extractor import extract_specs  # noqa: E402
from greentech_portal_automation.vlm_face_pointer import (  # noqa: E402
    extract_layout_via_pointer,
)
from greentech_portal_automation.vlm_layout import extract_layout  # noqa: E402

PLANSETS = PROJECT_ROOT / "data/practice-plansets"
WORK = PROJECT_ROOT / "reports/planset-pipeline/pointer-test"

GROUND_TRUTH = {
    "alvin-perkins":   {"total": 13, "rows": ["9p", "4p"]},
    "scott-design":    {"total": 20, "rows": ["5L", "15p"]},
    "steven-doyle":    {"total": 29, "rows": ["8p", "6p", "6p", "3p", "3p", "3p"]},
    "synthia-buice":   {"total": 17, "rows": ["3p", "3p", "3p", "4p", "4p"]},
    "planset-unnamed": {"total": 30, "rows": ["6p", "9p", "4p", "1L", "4p", "2p", "4L"]},
}

BATCH = [
    ("alvin-perkins",   "alvin-perkins.pdf",   2),
    ("scott-design",    "scott-design.pdf",    3),
    ("steven-doyle",    "steven-doyle.pdf",    3),
    ("synthia-buice",   "synthia-buice.pdf",   3),
    ("planset-unnamed", "planset-unnamed.pdf", 3),
]


def _split_orientation(rows: list[str]) -> tuple[int, int]:
    p, L = 0, 0
    for tag in rows:
        digits = "".join(c for c in tag if c.isdigit())
        n = int(digits) if digits else 0
        if tag.lower().endswith("l"):
            L += n
        else:
            p += n
    return p, L


def _flatten(face_breakdown: list[dict]) -> list[str]:
    out: list[str] = []
    for face in face_breakdown or []:
        out.extend(face.get("rows") or [])
    return out


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []

    for slug, fname, layout_page in BATCH:
        pdf_path = PLANSETS / fname
        gt = GROUND_TRUTH[slug]
        gt_p, gt_L = _split_orientation(gt["rows"])
        specs = extract_specs(pdf_path)
        text_total = specs.panel_total_count or 0
        print(f"\n=== {slug} | text={text_total} | gt={gt['total']} (p={gt_p}, L={gt_L}) ===")

        # --- POINTER hybrid ---
        t0 = time.time()
        try:
            ptr = extract_layout_via_pointer(pdf_path, layout_page,
                                             work_dir=WORK / "pointer" / slug)
        except Exception as exc:  # noqa: BLE001
            ptr, err = None, repr(exc)
            print(f"  POINTER CRASHED ({time.time()-t0:.1f}s): {err}")
        if ptr:
            v_rows = _flatten(ptr.get("face_breakdown", []))
            v_p, v_L = _split_orientation(v_rows)
            total_ok = ptr.get("panels_total", 0) == gt["total"]
            mix_ok = (v_p == gt_p and v_L == gt_L)
            grade = "FULL" if total_ok and mix_ok else (
                "COUNT-only" if total_ok else "MISS")
            print(f"  POINTER {grade:10s} panels={ptr.get('panels_total',0):3d} "
                  f"p={v_p} L={v_L}  ({time.time()-t0:.1f}s)")
            print(f"          rows: {' + '.join(v_rows)}")
            rows.append({"slug": slug, "method": "POINTER", "grade": grade,
                         "panels": ptr.get("panels_total", 0),
                         "p": v_p, "L": v_L, "rows": v_rows,
                         "secs": round(time.time() - t0, 1)})
        else:
            print(f"  POINTER NULL ({time.time()-t0:.1f}s)")
            rows.append({"slug": slug, "method": "POINTER", "grade": "FAIL",
                         "secs": round(time.time() - t0, 1)})

        # --- V4 baseline for direct compare ---
        t0 = time.time()
        try:
            v4 = extract_layout(pdf_path, panels_expected=text_total,
                                work_dir=WORK / "v4" / slug)
        except Exception as exc:  # noqa: BLE001
            v4, err = None, repr(exc)
            print(f"  V4 CRASHED ({time.time()-t0:.1f}s): {err}")
            continue
        if v4 and v4.ok:
            v_rows = _flatten(v4.face_breakdown or [])
            v_p, v_L = _split_orientation(v_rows)
            total_ok = v4.panels_total == gt["total"]
            mix_ok = (v_p == gt_p and v_L == gt_L)
            grade = "FULL" if total_ok and mix_ok else (
                "COUNT-only" if total_ok else "MISS")
            print(f"  V4      {grade:10s} panels={v4.panels_total:3d} "
                  f"p={v_p} L={v_L}  ({time.time()-t0:.1f}s)")
            print(f"          rows: {' + '.join(v_rows)}")
            rows.append({"slug": slug, "method": "V4", "grade": grade,
                         "panels": v4.panels_total,
                         "p": v_p, "L": v_L, "rows": v_rows,
                         "secs": round(time.time() - t0, 1)})

    (WORK / "results.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")

    print("\n\n=== SCOREBOARD ===")
    by_pair: dict[str, dict[str, dict]] = {}
    for r in rows:
        by_pair.setdefault(r["slug"], {})[r["method"]] = r

    def pts(grade: str) -> int:
        return {"FULL": 2, "COUNT-only": 1}.get(grade, 0)

    ptr_total, v4_total = 0, 0
    print(f"{'planset':<18}{'POINTER':>14}{'V4':>14}")
    print("-" * 46)
    for slug, both in by_pair.items():
        ptr_g = both.get("POINTER", {}).get("grade", "—")
        v4_g = both.get("V4", {}).get("grade", "—")
        ptr_total += pts(ptr_g)
        v4_total += pts(v4_g)
        print(f"{slug:<18}{ptr_g:>14}{v4_g:>14}")
    print(f"\n{'':<18}{ptr_total:>14}{v4_total:>14}  (max 10)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
