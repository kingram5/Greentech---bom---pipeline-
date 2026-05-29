"""Run the planset → BOM pipeline on a fixed local batch of practice plansets.

Skips the Gmail inbound transport (no actual email send-to-self) and invokes
process_email() directly with synthetic PlansetEmail records. The outbound BOM
email is real and sent through send_bom_email() to BOM_DEST_ADDRESS.

Use case: smoke-test the full pipeline (VLM layout → matrix swap → BOM PDF →
SMTP send) across multiple plansets in one shot without manually mailing each.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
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
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


_load_dotenv(PROJECT_ROOT / ".env")

from greentech_portal_automation.planset_inbox_watcher import (  # noqa: E402
    ParsedSubject,
    PlansetEmail,
)
from greentech_portal_automation.planset_pipeline import (  # noqa: E402
    DEFAULT_DEST_EMAIL,
    process_email,
)


# (job-name-for-subject, planset-filename, PO-number)
BATCH = [
    ("Alvin Perkins", "alvin-perkins.pdf", "PO-DTD-2026-001"),
    ("Scott Design", "scott-design.pdf", "PO-DTD-2026-002"),
    ("Steven Doyle", "steven-doyle.pdf", "PO-DTD-2026-003"),
    ("Synthia Buice", "synthia-buice.pdf", "PO-DTD-2026-004"),
    ("Unnamed Planset", "planset-unnamed.pdf", "PO-DTD-2026-005"),
]
INSTALLER = "Dawn to Dusk"
OUTBOX = PROJECT_ROOT / "reports/planset-pipeline/outbox-batch"
PLANSETS = PROJECT_ROOT / "data/practice-plansets"


def main() -> int:
    OUTBOX.mkdir(parents=True, exist_ok=True)
    dest = os.getenv("BOM_DEST_ADDRESS", DEFAULT_DEST_EMAIL)
    auto_send = "--no-send" not in sys.argv

    print(f"[batch] dest={dest}, auto_send={auto_send}, batch_size={len(BATCH)}")
    for job_name, fname, po in BATCH:
        pdf_path = PLANSETS / fname
        if not pdf_path.exists():
            print(f"  - {fname}: MISSING, skipping")
            continue
        email = PlansetEmail(
            uid=f"local-{po}",
            subject_raw=f"{INSTALLER} - {po} / {job_name}",
            parsed=ParsedSubject(
                customer_name=INSTALLER,
                po_number=po,
                job_name=job_name,
            ),
            pdf_filename=fname,
            pdf_path=pdf_path,
            received_at=datetime.now(timezone.utc),
        )
        print(f"\n[batch] processing {fname}")
        try:
            result = process_email(
                email,
                out_dir=OUTBOX,
                dest_address=dest,
                auto_send=auto_send,
                bypass_gate=False,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"  -> CRASHED: {type(exc).__name__}: {exc}")
            continue
        if result.ok:
            tag = f"SENT to {result.sent_to}" if result.sent_to else f"BUILT {result.bom_pdf_path}"
            print(f"  -> OK: {tag}")
        else:
            print(f"  -> FLAGGED: {result.flagged_reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
