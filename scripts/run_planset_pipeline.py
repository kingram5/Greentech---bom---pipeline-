"""Poll the planset Gmail inbox and run each new email through the BOM pipeline.

ENV required:
  GMAIL_IMAP_USER     -> meseeksingram@gmail.com
  GMAIL_IMAP_PASSWORD -> Gmail app password
  (SMTP defaults to the same creds; override with GMAIL_SMTP_USER/PASSWORD)
  BOM_FROM_ADDRESS    -> optional, defaults to GMAIL_IMAP_USER
  BOM_DEST_ADDRESS    -> defaults to kyle.ingram@greentechrenewables.com

Usage:
  python scripts/run_planset_pipeline.py                # single poll cycle
  python scripts/run_planset_pipeline.py --loop 300     # poll every 5 min
  python scripts/run_planset_pipeline.py --no-send      # build PDFs but don't email
"""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader — KEY=VALUE per line, skip blanks + #comments.
    No deps. Doesn't overwrite vars already in the environment."""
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


# Load .env from the project root before anything else reads os.environ.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_load_dotenv(_PROJECT_ROOT / ".env")


from greentech_portal_automation.planset_inbox_watcher import PlansetInboxWatcher
from greentech_portal_automation.planset_pipeline import (
    DEFAULT_DEST_EMAIL,
    PipelineResult,
    process_email,
)


WORK_DIR = Path("reports/planset-pipeline")
ATTACH_DIR = WORK_DIR / "attachments"
STATE_FILE = WORK_DIR / "processed_uids.json"
OUTBOX_DIR = WORK_DIR / "outbox"
FLAGGED_DIR = WORK_DIR / "flagged"


def run_cycle(*, auto_send: bool, dest: str, bypass_gate: bool = False) -> None:
    watcher = PlansetInboxWatcher(
        attachments_dir=ATTACH_DIR,
        state_file=STATE_FILE,
    )
    emails = watcher.poll_once()
    if not emails:
        print("[planset-pipeline] no new planset emails")
        return
    for email in emails:
        print(f"\n[planset-pipeline] processing UID {email.uid}: {email.subject_raw!r}")
        result: PipelineResult = process_email(
            email,
            out_dir=OUTBOX_DIR,
            dest_address=dest,
            auto_send=auto_send,
            bypass_gate=bypass_gate,
        )
        if result.ok:
            status = f"SENT to {result.sent_to}" if result.sent_to else f"BUILT (no-send) at {result.bom_pdf_path}"
            print(f"  -> OK: {status}")
        else:
            FLAGGED_DIR.mkdir(parents=True, exist_ok=True)
            flag_file = FLAGGED_DIR / f"{email.uid}.txt"
            flag_file.write_text(
                f"Subject: {email.subject_raw}\nPDF: {email.pdf_path}\nReason: {result.flagged_reason}\n",
                encoding="utf-8",
            )
            print(f"  -> FLAGGED: {result.flagged_reason}")
            print(f"     details -> {flag_file}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--loop", type=int, default=0, help="Poll every N seconds (0 = single cycle)")
    ap.add_argument("--no-send", action="store_true", help="Build PDFs but skip the outbound email")
    ap.add_argument("--bypass-gate", action="store_true",
                    help="On CV confidence-gate failure, build a naive layout + send anyway with REVIEW prefix")
    ap.add_argument("--dest", default=os.getenv("BOM_DEST_ADDRESS", DEFAULT_DEST_EMAIL))
    args = ap.parse_args()

    auto_send = not args.no_send
    if args.loop <= 0:
        run_cycle(auto_send=auto_send, dest=args.dest, bypass_gate=args.bypass_gate)
        return 0

    print(f"[planset-pipeline] polling every {args.loop}s, dest={args.dest}, send={auto_send}, bypass_gate={args.bypass_gate}")
    while True:
        try:
            run_cycle(auto_send=auto_send, dest=args.dest, bypass_gate=args.bypass_gate)
        except KeyboardInterrupt:
            return 0
        except Exception as exc:  # noqa: BLE001 — keep loop alive
            print(f"[planset-pipeline] cycle errored: {type(exc).__name__}: {exc}")
        time.sleep(args.loop)


if __name__ == "__main__":
    raise SystemExit(main())
