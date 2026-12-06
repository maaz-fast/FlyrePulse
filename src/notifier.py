"""Gmail SMTP notifier for FlyerPulse CI success and failure emails."""

from __future__ import annotations

import argparse
import os
import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Optional

from config.settings import SMTP_HOST, SMTP_PORT


def _required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def _split_addresses(value: str) -> list[str]:
    """Accept comma- or semicolon-separated addresses."""
    return [part.strip() for part in value.replace(";", ",").split(",") if part.strip()]


def _dedupe_addresses(values: list[str]) -> list[str]:
    seen: set[str] = set()
    unique: list[str] = []
    for value in values:
        key = value.lower()
        if key not in seen:
            seen.add(key)
            unique.append(value)
    return unique


def send_email(subject: str, body: str, attachment_path: Optional[Path] = None) -> None:
    user = _required_env("SMTP_USER")
    password = _required_env("SMTP_PASS")
    mail_to = _split_addresses(_required_env("MAIL_TO"))
    primary = _split_addresses(os.environ.get("MAIL_PRIMARY", ""))

    # MAIL_PRIMARY lets a report go to someone else while the owner stays on CC.
    if primary:
        recipients = primary
        cc_recipients = mail_to + _split_addresses(os.environ.get("MAIL_CC", ""))
    else:
        recipients = mail_to
        cc_recipients = _split_addresses(os.environ.get("MAIL_CC", ""))

    recipients = _dedupe_addresses(recipients)
    to_keys = {address.lower() for address in recipients}
    cc_recipients = [
        address for address in _dedupe_addresses(cc_recipients)
        if address.lower() not in to_keys
    ]

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = ", ".join(recipients)
    if cc_recipients:
        msg["Cc"] = ", ".join(cc_recipients)
    msg.set_content(body)

    if attachment_path:
        path = Path(attachment_path)
        if not path.exists():
            raise FileNotFoundError(path)
        msg.add_attachment(
            path.read_bytes(),
            maintype="application",
            subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename=path.name,
        )

    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=60) as server:
        server.starttls()
        server.login(user, password)
        server.send_message(msg)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--subject", required=True)
    parser.add_argument("--body", required=True)
    parser.add_argument("--attachment")
    args = parser.parse_args()
    send_email(args.subject, args.body, Path(args.attachment) if args.attachment else None)
    print("Email sent.")


if __name__ == "__main__":
    main()
