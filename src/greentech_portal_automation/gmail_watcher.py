from __future__ import annotations

import imaplib
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email import message_from_bytes
from email.message import Message
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Iterable


@dataclass(slots=True)
class AttachmentPayload:
    filename: str
    content: bytes


@dataclass(slots=True)
class DownloadedAttachment:
    uid: str
    filename: str
    path: Path


class GmailAttachmentWatcher:
    """Poll Gmail over IMAP and save the first .xlsx attachment locally.

    v1 keeps filtering loose on purpose. We scan for any .xlsx attachment and
    write the first one we see to the local stock path.
    """

    def __init__(
        self,
        *,
        host: str | None = None,
        username: str | None = None,
        password: str | None = None,
        target_path: str | Path,
        mailbox: str = "INBOX",
    ):
        self.host = host or os.getenv("GMAIL_IMAP_HOST", "imap.gmail.com")
        self.username = username or os.getenv("GMAIL_IMAP_USER", "")
        self.password = password or os.getenv("GMAIL_IMAP_PASSWORD", "")
        self.target_path = Path(target_path)
        self.mailbox = mailbox

    def poll_once(self) -> list[DownloadedAttachment]:
        if not self.username or not self.password:
            raise RuntimeError("Gmail IMAP credentials are not configured")

        saved: list[DownloadedAttachment] = []
        with imaplib.IMAP4_SSL(self.host) as client:
            client.login(self.username, self.password)
            client.select(self.mailbox)
            status, data = client.search(None, "ALL")
            if status != "OK":
                return []
            for uid in reversed(data[0].split()):
                status, parts = client.fetch(uid, "(RFC822)")
                if status != "OK" or not parts or not parts[0]:
                    continue
                raw = parts[0][1]
                msg = message_from_bytes(raw)
                if not _is_recent_message(msg):
                    continue
                # TODO(kyle-filters): tighten the broad mailbox scan once Kyle sends
                # sender, subject, exact filename, and the preferred time-of-day window.
                # v1 intentionally stays loose: any .xlsx attachment from any sender
                # in the last 24h is eligible.
                for attachment in iter_xlsx_attachments(msg):
                    self.target_path.parent.mkdir(parents=True, exist_ok=True)
                    self.target_path.write_bytes(attachment.content)
                    saved.append(DownloadedAttachment(uid=uid.decode(), filename=attachment.filename, path=self.target_path))
                    return saved
        return saved


def _is_recent_message(msg: Message) -> bool:
    header = msg.get("Date")
    if not header:
        return False
    try:
        dt = parsedate_to_datetime(header)
    except Exception:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    return now - timedelta(hours=24) <= dt.astimezone(timezone.utc) <= now + timedelta(minutes=5)


def iter_xlsx_attachments(msg: Message) -> Iterable[AttachmentPayload]:
    if msg.is_multipart():
        for part in msg.walk():
            filename = part.get_filename()
            if not filename or not filename.lower().endswith(".xlsx"):
                continue
            payload = part.get_payload(decode=True) or b""
            yield AttachmentPayload(filename=filename, content=payload)
