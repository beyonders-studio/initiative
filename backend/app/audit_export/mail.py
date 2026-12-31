"""The exporter's own emails, from the app's locale files."""

from __future__ import annotations

import html
import smtplib
import ssl
from email.message import EmailMessage

from app.audit_export.config import Mail
from app.core.email_i18n import translate

_TIMEOUT_SECONDS = 30


def _message(
    kind: str, *, locale: str, link: str | None, **values: str
) -> EmailMessage:
    def say(part: str, *, escape: bool) -> str:
        return translate(f"auditExport.{kind}.{part}", locale, escape=escape, **values)

    message = EmailMessage()
    message["Subject"] = say("subject", escape=False)
    body = say("body", escape=False)
    message.set_content(f"{body}\n\n{link}\n" if link else f"{body}\n")
    button = (
        f'<p><a href="{html.escape(link)}">{say("button", escape=True)}</a></p>'
        if link
        else ""
    )
    message.add_alternative(
        '<html><body style="font-family:sans-serif;color:#0f172a">'
        f"<h2>{say('subject', escape=True)}</h2><p>{say('body', escape=True)}</p>"
        f"{button}</body></html>",
        subtype="html",
    )
    return message


def send(
    mail: Mail,
    to: str,
    kind: str,
    *,
    locale: str,
    link: str | None = None,
    **values: str,
) -> None:
    """Send one of the exporter's emails: ``ready``, ``failed``, ``refused`` to
    whoever asked, ``made`` to the community's other superadmins."""
    message = _message(kind, locale=locale, link=link, **values)
    message["From"], message["To"] = mail.from_address, to
    context = ssl.create_default_context()
    if not mail.reject_unauthorized:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    if mail.secure:
        client: smtplib.SMTP = smtplib.SMTP_SSL(
            mail.host, mail.port, context=context, timeout=_TIMEOUT_SECONDS
        )
    else:
        client = smtplib.SMTP(mail.host, mail.port, timeout=_TIMEOUT_SECONDS)
    with client:
        if not mail.secure:
            client.ehlo()
            # The link is worth protecting on the way: only a server with no
            # login to protect may go without.
            if client.has_extn("starttls") or mail.username:
                client.starttls(context=context)
                client.ehlo()
        if mail.username and mail.password:
            client.login(mail.username, mail.password)
        client.send_message(message)
