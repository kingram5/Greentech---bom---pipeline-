"""Poll Gmail for planset emails (PDF attachment + subject in the
'Customer - PO # / Job Name' format) and surface them as structured records.

Forked from `gmail_watcher.py` (which fetches the daily stock Excel). Same IMAP
auth pattern but filters for PDF attachments and parses the subject line.
"""
from __future__ import annotations

import imaplib
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email import message_from_bytes
from email.message import Message
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Iterable


@dataclass(slots=True)
class PdfAttachment:
    filename: str
    content: bytes


@dataclass(slots=True)
class ParsedSubject:
    customer_name: str
    po_number: str
    job_name: str | None


@dataclass(slots=True)
class PlansetEmail:
    uid: str
    subject_raw: str
    parsed: ParsedSubject
    pdf_filename: str
    pdf_path: Path
    received_at: datetime


# Subject format Kyle promised: "Customer name - PO # / Job Name".
# Require space-dash-space as the customer|PO delimiter so installer names
# that contain hyphens (e.g. "Dawn-to-Dusk") aren't split on the wrong dash.
_SUBJECT_RE = re.compile(
    r"^\s*(?P<customer>.+?)\s+-\s+(?P<po>[^/]+?)\s*(?:/\s*(?P<job>.+?))?\s*$"
)


def parse_subject(subject: str) -> ParsedSubject | None:
    """Pull customer name + PO number + (optional) job name from the subject.
    Returns None if the subject doesn't match the agreed format."""
    if not subject:
        return None
    # Strip common email-client prefixes (Re:, Fwd:, etc.) before parsing.
    s = re.sub(r"^(?:re|fwd|fw)\s*:\s*", "", subject.strip(), flags=re.IGNORECASE)
    m = _SUBJECT_RE.match(s)
    if not m:
        return None
    customer = m.group("customer").strip()
    po = m.group("po").strip()
    job = (m.group("job") or "").strip() or None
    if not customer or not po:
        return None
    return ParsedSubject(customer_name=customer, po_number=po, job_name=job)


def iter_pdf_attachments(msg: Message) -> Iterable[PdfAttachment]:
    """Yield every PDF attachment in the message."""
    if not msg.is_multipart():
        return
    for part in msg.walk():
        filename = part.get_filename()
        if not filename or not filename.lower().endswith(".pdf"):
            continue
        payload = part.get_payload(decode=True) or b""
        if not payload:
            continue
        yield PdfAttachment(filename=filename, content=payload)


class PlansetInboxWatcher:
    """Poll Gmail over IMAP for planset emails and download their PDFs.

    Uses a JSON state file to remember which UIDs have been processed so the
    same email isn't re-handled across polls.
    """

    def __init__(
        self,
        *,
        host: str | None = None,
        username: str | None = None,
        password: str | None = None,
        attachments_dir: str | Path,
        state_file: str | Path,
        mailbox: str = "INBOX",
        lookback_hours: int = 72,
    ):
        self.host = host or os.getenv("GMAIL_IMAP_HOST", "imap.gmail.com")
        self.username = username or os.getenv("GMAIL_IMAP_USER", "")
        self.password = password or os.getenv("GMAIL_IMAP_PASSWORD", "")
        self.attachments_dir = Path(attachments_dir)
        self.state_file = Path(state_file)
        self.mailbox = mailbox
        self.lookback_hours = lookback_hours

    def _load_processed(self) -> set[str]:
        if not self.state_file.exists():
            return set()
        try:
            return set(json.loads(self.state_file.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError):
            return set()

    def _save_processed(self, processed: set[str]) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(sorted(processed)), encoding="utf-8")

    def poll_once(self) -> list[PlansetEmail]:
        if not self.username or not self.password:
            raise RuntimeError("Gmail IMAP credentials are not configured")
        processed = self._load_processed()
        new_emails: list[PlansetEmail] = []

        with imaplib.IMAP4_SSL(self.host) as client:
            client.login(self.username, self.password)
            client.select(self.mailbox)
            # Server-side date filter: IMAP SINCE takes DD-Mon-YYYY format and is
            # day-granular. Use lookback_hours, rounded up to whole days + 1 buffer.
            days = max(1, int((self.lookback_hours + 23) // 24) + 1)
            since_date = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%d-%b-%Y")
            status, data = client.search(None, f'(SINCE "{since_date}")')
            if status != "OK":
                return []

            for raw_uid in reversed(data[0].split()):
                uid = raw_uid.decode()
                if uid in processed:
                    continue
                status, parts = client.fetch(raw_uid, "(RFC822)")
                if status != "OK" or not parts or not parts[0]:
                    continue
                msg = message_from_bytes(parts[0][1])
                if not _is_within_lookback(msg, self.lookback_hours):
                    continue

                subject = (msg.get("Subject") or "").strip()
                parsed = parse_subject(subject)
                if not parsed:
                    # Mark seen so we don't keep parsing this same non-matching
                    # mail forever (Kyle can fix the subject and resend).
                    processed.add(uid)
                    continue

                pdfs = list(iter_pdf_attachments(msg))
                if not pdfs:
                    processed.add(uid)
                    continue

                # Save the FIRST PDF attachment — if multiple, log a warning later.
                pdf = pdfs[0]
                self.attachments_dir.mkdir(parents=True, exist_ok=True)
                safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", pdf.filename) or f"{uid}.pdf"
                save_path = self.attachments_dir / f"{uid}_{safe_name}"
                save_path.write_bytes(pdf.content)

                received_at = _parse_date(msg.get("Date"))
                new_emails.append(
                    PlansetEmail(
                        uid=uid,
                        subject_raw=subject,
                        parsed=parsed,
                        pdf_filename=pdf.filename,
                        pdf_path=save_path,
                        received_at=received_at,
                    )
                )
                processed.add(uid)

        self._save_processed(processed)
        return new_emails


def _is_within_lookback(msg: Message, hours: int) -> bool:
    dt = _parse_date(msg.get("Date"))
    now = datetime.now(timezone.utc)
    return now - timedelta(hours=hours) <= dt <= now + timedelta(minutes=5)


def _parse_date(header: str | None) -> datetime:
    if not header:
        return datetime.now(timezone.utc)
    try:
        dt = parsedate_to_datetime(header)
    except Exception:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
