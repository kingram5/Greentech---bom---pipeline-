"""Send the rendered Bid Request PDF from meseeksingram@gmail.com out to the
destination address (kyle.ingram@greentechrenewables.com by default).

Uses Gmail SMTP with the same app-password credentials as the IMAP watcher.
"""
from __future__ import annotations

import os
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path


@dataclass(slots=True)
class SmtpConfig:
    host: str = "smtp.gmail.com"
    port: int = 465
    username: str = ""
    password: str = ""
    from_address: str = ""  # defaults to username


def smtp_config_from_env() -> SmtpConfig:
    """Load SMTP creds from env. Reuses the GMAIL_IMAP_USER/PASSWORD pair so
    only one app password needs to be configured."""
    user = os.getenv("GMAIL_SMTP_USER") or os.getenv("GMAIL_IMAP_USER", "")
    password = os.getenv("GMAIL_SMTP_PASSWORD") or os.getenv("GMAIL_IMAP_PASSWORD", "")
    return SmtpConfig(
        host=os.getenv("GMAIL_SMTP_HOST", "smtp.gmail.com"),
        port=int(os.getenv("GMAIL_SMTP_PORT", "465")),
        username=user,
        password=password,
        from_address=os.getenv("BOM_FROM_ADDRESS") or user,
    )


def _cc_from_env() -> list[str]:
    """Pull BOM_CC_ADDRESSES from env (comma-separated). Empty list if unset."""
    raw = os.getenv("BOM_CC_ADDRESSES", "").strip()
    if not raw:
        return []
    return [a.strip() for a in raw.split(",") if a.strip()]


def send_bom_email(
    *,
    to_address: str,
    subject: str,
    body: str,
    pdf_path: str | Path,
    pdf_filename: str | None = None,
    config: SmtpConfig | None = None,
    cc_addresses: list[str] | None = None,
) -> None:
    """Send `pdf_path` as an attachment via Gmail SMTP.

    Defaults:
      - to: provided
      - cc: from BOM_CC_ADDRESSES env (comma-separated) if cc_addresses=None
      - from: configured Gmail account (meseeksingram@gmail.com expected)
      - attachment named after the pdf file unless overridden
    """
    cfg = config or smtp_config_from_env()
    if not cfg.username or not cfg.password:
        raise RuntimeError("Gmail SMTP credentials are not configured")

    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        raise FileNotFoundError(f"BOM PDF not found: {pdf_path}")

    msg = EmailMessage()
    msg["From"] = cfg.from_address or cfg.username
    msg["To"] = to_address
    cc_list = cc_addresses if cc_addresses is not None else _cc_from_env()
    if cc_list:
        msg["Cc"] = ", ".join(cc_list)
    msg["Subject"] = subject
    msg.set_content(body)

    msg.add_attachment(
        pdf_path.read_bytes(),
        maintype="application",
        subtype="pdf",
        filename=pdf_filename or pdf_path.name,
    )

    context = ssl.create_default_context()
    with smtplib.SMTP_SSL(cfg.host, cfg.port, context=context) as smtp:
        smtp.login(cfg.username, cfg.password)
        smtp.send_message(msg)
