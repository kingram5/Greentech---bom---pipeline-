"""Bulk text extraction from planset PDFs.

Reads each planset PDF, extracts text from the cover/scope/attachment-plan pages
(typically pages 3-8), and emits a single consolidated text dump that Claude
can scan to build planset-input JSONs without opening each PDF individually.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pdfplumber


DEFAULT_FOLDER = Path(r"C:\Users\kylei\Box\000 - DFW Customers\Kyle Ingram\Plansets and BOMs")


def _strip_planset(stem: str) -> str:
    """Strip 'PLANSET' / 'Planset' suffix from a planset file stem (case-insensitive)."""
    import re
    return re.sub(r"\s*planset\s*$", "", stem, flags=re.IGNORECASE).strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--folder", default=str(DEFAULT_FOLDER))
    parser.add_argument("--pages", default="3-8", help="Page range, inclusive (e.g., 3-8)")
    parser.add_argument("--orders", nargs="*", help="Specific orders to extract; default = all")
    parser.add_argument("--out", default=None, help="Output text file; defaults to stdout")
    args = parser.parse_args(argv)

    folder = Path(args.folder)
    start, end = (int(x) for x in args.pages.split("-"))

    # Case-insensitive match — picks up "PLANSET" (batch 1) and "Planset" (batch 3) naming.
    planset_files = sorted(
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() == ".pdf" and "planset" in p.stem.lower()
    )
    if args.orders:
        wanted = set(args.orders)
        planset_files = [p for p in planset_files if _strip_planset(p.stem) in wanted]

    chunks: list[str] = []
    for path in planset_files:
        order = _strip_planset(path.stem)
        chunks.append(f"\n{'=' * 78}\nORDER {order}  ({path.name})\n{'=' * 78}\n")
        try:
            with pdfplumber.open(path) as pdf:
                for i in range(start - 1, min(end, len(pdf.pages))):
                    text = pdf.pages[i].extract_text() or ""
                    chunks.append(f"--- page {i+1} ---\n{text}\n")
        except Exception as exc:
            chunks.append(f"[ERROR opening {path}: {exc}]\n")

    output = "\n".join(chunks)
    if args.out:
        Path(args.out).write_text(output, encoding="utf-8")
        print(f"[wrote] {args.out}  ({len(output):,} chars)")
    else:
        print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
