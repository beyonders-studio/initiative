"""Reading a saved email or web page, in a worker process, for
:mod:`worker_host`.

The host loads this module by path and calls :func:`start` with ``<answer
bytes> <address space bytes>``; this imports the standard library, lxml and oxmsg
and nothing of Initiative.

A request is ``{"path", "type"}``: a file on disk, and its type. The answer is
``{"html", "subject", "sender", "to", "cc", "sent_at", "attachments"}``: a page
to show in a frame that runs and loads nothing, and, for an email, what stands
above it. Pictures and styles the file carries are written into the page, up to
the answer's bytes; what is past them, or on the internet, is left out.

It is ``{"too_large": true}`` for one whose own text passes the answer's bytes,
and ``{"error"}`` for one that cannot be read. The process's address space is
bounded where the platform allows it; a read that runs out of memory is
answered as too large, with ``"replace": true``, and the worker exits.
"""

from __future__ import annotations

import base64
import plistlib
import re
from collections.abc import Callable
from datetime import UTC
from email import message_from_bytes, policy
from email.header import decode_header, make_header
from email.message import EmailMessage
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from lxml.html import HTMLParser, document_fromstring, tostring
from oxmsg import Message

#: The page may load only what is written into it. The frame holds it to this
#: before any of the file's own markup is read, beside the frame's sandbox.
_HEAD = (
    '<!doctype html><meta charset="utf-8">'
    '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
    "img-src data:; font-src data:; style-src 'unsafe-inline'\">"
    "<style>body{background:#fff;color:#000;font-family:sans-serif}</style>"
)
#: What names a picture. ``srcset`` names its other sizes, which would be
#: chosen over the one written in, so it goes.
_ADDRESSES = frozenset({"src", "background", "href", "xlink:href"})
#: What goes somewhere when it is chosen, by mouse or keyboard.
_LINKS = frozenset({"a", "area"})
#: What sends the page elsewhere, or gives a link its address back.
_DROPPED = frozenset({"base", "meta", "script", "set", "animate"})
_CSS_ADDRESS = re.compile(r"""url\(\s*(["']?)(.*?)\1\s*\)""", re.IGNORECASE | re.DOTALL)

#: What is written into the page; a file may name any type for a part.
_SHOWN = re.compile(r"(?:image|font)/[\w.+-]+")

#: What a file carries, by its address: its media type and its bytes.
_Parts = dict[str, tuple[str, bytes]]


class _TooLarge(Exception):
    pass


def _text(data: bytes, charset: str | None) -> str:
    try:
        return data.decode(charset or "utf-8", "replace")
    except LookupError:
        return data.decode("utf-8", "replace")


def _page(html: str, parts: _Parts, base: str, limit: int) -> str:
    """``html`` with the ``parts`` it names written into it, and nothing in it
    that leads out of it."""
    left = limit - len(html)
    if left < 0:
        raise _TooLarge
    if not html.strip():
        return _HEAD
    page = document_fromstring(
        html.encode("utf-8", "replace"),
        parser=HTMLParser(encoding="utf-8", huge_tree=True),
    )
    for element in page.iter("base"):
        base = urljoin(base, element.get("href", ""))
        break

    def part(address: str, near: str) -> tuple[str, bytes]:
        return parts.get(address) or parts.get(urljoin(near, address)) or ("", b"")

    def written(address: str, near: str) -> str | None:
        nonlocal left
        media, data = part(address, near)
        size = len(data) * 4 // 3 + 64
        if not _SHOWN.fullmatch(media) or size > left:
            return None
        left -= size
        return f"data:{media};base64,{base64.b64encode(data).decode()}"

    def css(text: str, near: str) -> str:
        def address(m: re.Match[str]) -> str:
            found = written(m[2], near)
            return f"url({found})" if found else m[0]

        # Nothing in a sheet may end the element it is written in.
        return _CSS_ADDRESS.sub(address, text).replace("</", "<\\/")

    for element in list(page.iter()):
        if not isinstance(element.tag, str):
            continue
        if element.tag in _DROPPED:
            element.drop_tree()
            continue
        if element.tag == "link":
            address = element.get("href", "").strip()
            media, data = part(address, base)
            if media != "text/css" or len(data) > left:
                element.drop_tree()
                continue
            left -= len(data)
            element.tag = "style"
            element.attrib.clear()
            element.text = css(_text(data, None), urljoin(base, address))
            continue
        if element.tag == "style":
            element.text = css(element.text or "", base)
        for name, value in list(element.attrib.items()):
            if name == "style":
                element.set(name, css(value, base))
            elif name == "srcset" or name.endswith("href") and element.tag in _LINKS:
                del element.attrib[name]
            elif name in _ADDRESSES and (found := written(value.strip(), base)):
                element.set(name, found)
    return _HEAD + tostring(page, encoding="unicode", method="html")


def _plain(text: str) -> str:
    return (
        '<pre style="white-space:pre-wrap;overflow-wrap:anywhere;font:inherit">'
        f"{escape(text)}</pre>"
    )


def _part_bytes(part: EmailMessage) -> bytes:
    data = part.get_payload(decode=True)
    return data if isinstance(data, bytes) else b""


def _content_id(part: EmailMessage) -> str | None:
    """The address by which a text names ``part``."""
    name = str(part["content-id"] or "").strip().strip("<>")
    return f"cid:{name}" if name else None


def _mime(data: bytes, limit: int, *, email: bool) -> dict[str, Any]:
    """An email, or a page saved as one."""
    message = message_from_bytes(data, policy=policy.default)
    body = message.get_body(("html", "plain"))
    parts: _Parts = {}
    for part in message.walk():
        if part.is_multipart() or part is body:
            continue
        located = str(part["content-location"] or "").strip()
        for name in (located, _content_id(part)):
            if name:
                parts[name] = (part.get_content_type(), _part_bytes(part))
    html, base = "", ""
    if body is not None:
        text = _text(_part_bytes(body), body.get_content_charset())
        html = text if body.get_content_subtype() == "html" else _plain(text)
        base = str(body["content-location"] or "").strip()
    page = {"html": _page(html, parts, base, limit)}
    if not email:
        return page
    return page | {
        "subject": _header(message, "subject"),
        "sender": _header(message, "from"),
        "to": _header(message, "to"),
        "cc": _header(message, "cc"),
        "sent_at": _sent_at(message),
        # A picture the text shows is in the page, not beside it.
        "attachments": [
            part.get_filename() or part.get_content_type()
            for part in message.iter_attachments()
            if (part.is_attachment() or part.get_filename())
            and ((shown := _content_id(part)) is None or shown not in html)
        ],
    }


def _header(message: EmailMessage, name: str) -> str | None:
    try:
        return str(message[name] or "") or None
    except Exception:  # a header the parser cannot make sense of
        return None


def _sent_at(message: EmailMessage) -> str | None:
    try:
        sent = message["date"].datetime
        if sent is None:
            return None
        # One that names no zone is in UTC (RFC 5322).
        return (sent if sent.tzinfo else sent.replace(tzinfo=UTC)).isoformat()
    except Exception:  # none, or not a date
        return None


def _outlook_says(text: str | None) -> str | None:
    """A line Outlook keeps as it was sent: encoded, folded or padded."""
    if not text:
        return None
    try:
        text = str(make_header(decode_header(text)))
    except Exception:  # not an encoding there is
        pass
    return " ".join(text.replace("\0", "").split()) or None


def _outlook(data: bytes, limit: int) -> dict[str, Any]:
    message = Message.load(data)
    parts: _Parts = {}
    attachments: list[str] = []
    html = message.html_body
    for attachment in message.attachments:
        # PidTagAttachContentId, by which the text names a picture in it.
        content_id = attachment.properties.str_prop_value(0x3712)
        if html and content_id and f"cid:{content_id}" in html:
            parts[f"cid:{content_id}"] = (
                attachment.mime_type or "",
                attachment.file_bytes or b"",
            )
        else:
            attachments.append(attachment.file_name or attachment.mime_type or "")
    headers = {k.lower(): v for k, v in message.message_headers.items()}
    everyone = ", ".join(
        f"{r.name} <{r.email_address}>" if r.email_address != r.name else r.name
        for r in message.recipients
    )
    sent = message.sent_date
    return {
        "html": _page(html or _plain(message.body or ""), parts, "", limit),
        "subject": _outlook_says(message.subject),
        "sender": _outlook_says(message.sender),
        "to": _outlook_says(headers.get("to") or everyone),
        "cc": _outlook_says(headers.get("cc")),
        "sent_at": sent.isoformat() if sent else None,
        "attachments": attachments,
    }


def _webarchive(data: bytes, limit: int) -> dict[str, Any]:
    archive = plistlib.loads(data)
    main = archive["WebMainResource"]
    parts: _Parts = {
        part["WebResourceURL"]: (
            part.get("WebResourceMIMEType", ""),
            part["WebResourceData"],
        )
        for part in archive.get("WebSubresources", ())
    }
    text = _text(main["WebResourceData"], main.get("WebResourceTextEncodingName"))
    if main.get("WebResourceMIMEType") == "text/plain":
        text = _plain(text)
    return {"html": _page(text, parts, main.get("WebResourceURL", ""), limit)}


def _apple(data: bytes, limit: int) -> dict[str, Any]:
    """Apple Mail's file: the length of a message, the message, and what Mail
    noted of it."""
    length, _, rest = data.partition(b"\n")
    return _mime(rest[: int(length)], limit, email=True)


_READERS: dict[str, Callable[[bytes, int], dict[str, Any]]] = {
    "eml": lambda data, limit: _mime(data, limit, email=True),
    "emlx": _apple,
    "msg": _outlook,
    "mhtml": lambda data, limit: _mime(data, limit, email=False),
    "webarchive": _webarchive,
}


def answer(request: dict[str, Any], limit: int) -> dict[str, Any]:
    """What a saved email or page shows, or why it can't be read."""
    try:
        return _READERS[request["type"]](Path(request["path"]).read_bytes(), limit)
    except _TooLarge:
        return {"too_large": True}
    except MemoryError:
        return {"too_large": True, "replace": True}
    except Exception as error:  # every read failure is one answer
        return {"error": str(error) or type(error).__name__}


def start(arguments: list[str]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Set the process's bounds, and answer requests within them."""
    limit, address_space = (int(value) for value in arguments)
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (address_space, address_space))
    except ImportError, ValueError, OSError:
        pass
    return lambda request: answer(request, limit)
