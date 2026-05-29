"""Dump text from the practice planset batch so I can read equipment schedules
and build BOM inputs. Flags image-only (scanned) plansets that yield no text."""
from __future__ import annotations

from pathlib import Path

import pdfplumber

FOLDER = Path(r"C:\Answer\projects\greentech-portal-automation\data\practice-plansets")
OUT = Path(r"C:\Answer\projects\greentech-portal-automation\reports\practice-batch.txt")
MAX_PAGES = 14

chunks: list[str] = []
summary: list[str] = []
for path in sorted(FOLDER.glob("*.pdf")):
    chunks.append(f"\n{'=' * 80}\nFILE: {path.name}\n{'=' * 80}\n")
    total_chars = 0
    npages = 0
    try:
        with pdfplumber.open(path) as pdf:
            npages = len(pdf.pages)
            for i in range(min(MAX_PAGES, npages)):
                text = pdf.pages[i].extract_text() or ""
                total_chars += len(text)
                if text.strip():
                    chunks.append(f"--- {path.name} page {i + 1}/{npages} ---\n{text}\n")
    except Exception as exc:  # noqa: BLE001
        chunks.append(f"[ERROR opening {path.name}: {exc}]\n")
    flag = "SCANNED/IMAGE-ONLY (no text)" if total_chars < 200 else f"{total_chars} chars"
    summary.append(f"{path.name:28s} {npages:2d} pages  {flag}")

header = "SUMMARY\n" + "\n".join(summary) + "\n"
OUT.write_text(header + "\n".join(chunks), encoding="utf-8")
print(header)
print(f"[wrote] {OUT} ({OUT.stat().st_size:,} bytes)")
