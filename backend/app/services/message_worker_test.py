"""What a saved email or web page shows: only what is in the file."""

from __future__ import annotations

import plistlib
from email.message import EmailMessage
from pathlib import Path
from types import MappingProxyType

import pytest

from app.services import message_worker

_LIMIT = 1_000_000
_PNG = b"\x89PNG picture"


def _read(tmp_path: Path, file_type: str, data: bytes, limit: int = _LIMIT) -> dict:
    path = tmp_path / "file"
    path.write_bytes(data)
    return message_worker.answer({"path": str(path), "type": file_type}, limit)


def _email() -> bytes:
    message = EmailMessage()
    message["From"] = "Ana <ana@example.com>"
    message["To"] = "ben@example.com"
    message["Subject"] = "Minutes \u2013 May"
    message["Date"] = "Thu, 31 Dec 2026 10:00:00 +0200"
    message.set_content("plain")
    message.add_alternative(
        '<img src="cid:logo"><img src="https://example.com/seen.gif">', subtype="html"
    )
    html = message.get_payload()[1]
    html.add_related(_PNG, "image", "png", cid="<logo>", filename="logo.png")
    message.add_attachment(b"x", "application", "pdf", filename="minutes.pdf")
    return message.as_bytes()


@pytest.mark.parametrize("file_type", ["eml", "emlx"])
def test_an_email_shows_its_text_and_what_stands_above_it(tmp_path, file_type) -> None:
    data = _email()
    if file_type == "emlx":
        data = b"%d\n" % len(data) + data + b"<plist></plist>"
    read = _read(tmp_path, file_type, data)
    assert read["html"].startswith(message_worker._HEAD)
    assert 'src="data:image/png;base64,' in read["html"]
    # Named as it was: the page's own policy is what keeps it from loading.
    assert "https://example.com/seen.gif" in read["html"]
    assert {k: v for k, v in read.items() if k != "html"} == {
        "subject": "Minutes \u2013 May",
        "sender": "Ana <ana@example.com>",
        "to": "ben@example.com",
        "cc": None,
        "sent_at": "2026-12-31T10:00:00+02:00",
        "attachments": ["minutes.pdf"],
    }


def test_a_plain_email_shows_its_markup_as_words(tmp_path) -> None:
    read = _read(tmp_path, "eml", b"From: a@example.com\r\n\r\n<script>x</script>")
    assert "&lt;script&gt;" in read["html"]
    assert (read["sent_at"], read["attachments"]) == (None, [])


def test_a_saved_page_shows_with_the_parts_it_names(tmp_path) -> None:
    html = b'<link href="/a.css"><img srcset="big.png 2x" src="p.png">'
    css = b"@import url(/a.css); /*<b>x</b></style>*/ body{background:url('p.png')}"
    parts = [
        ("https://example.com/a.css", "text/css", css),
        ("https://example.com/p.png", "image/png", _PNG),
        # A type that would leave the attribute it is written into.
        ("https://example.com/x.png", 'image/png"><b>', _PNG),
    ]
    archive = plistlib.dumps(
        {
            "WebMainResource": {
                "WebResourceURL": "https://example.com/",
                "WebResourceData": html + b'<img src="x.png">',
                "WebResourceMIMEType": "text/html",
            },
            "WebSubresources": [
                {
                    "WebResourceURL": url,
                    "WebResourceMIMEType": media,
                    "WebResourceData": data,
                }
                for url, media, data in parts
            ],
        }
    )
    page = _read(tmp_path, "webarchive", archive)["html"]
    # Its sheet stands where it was named, with the picture the sheet names.
    assert "<link" not in page
    assert "body{background:url(data:image/png;base64," in page
    assert "<b>x<\\/b><\\/style>" in page
    assert ' src="data:image/png;base64,' in page
    assert " srcset=" not in page
    assert '<img src="x.png">' in page

    saved = (
        b"MIME-Version: 1.0\r\n"
        b'Content-Type: multipart/related; type="text/html"; boundary="b"\r\n\r\n'
        b"--b\r\nContent-Type: text/html\r\n"
        b"Content-Location: https://example.com/\r\n\r\n" + html + b"\r\n"
        b"--b\r\nContent-Type: image/png\r\nContent-Transfer-Encoding: base64\r\n"
        b"Content-Location: https://example.com/p.png\r\n\r\nAAAA\r\n--b--\r\n"
    )
    read = _read(tmp_path, "mhtml", saved)
    assert ' src="data:image/png;base64,AAAA"' in read["html"]
    assert set(read) == {"html"}


def test_nothing_in_a_page_leads_out_of_it(tmp_path) -> None:
    html = (
        "<base href=https://example.com/><meta http-equiv=refresh content=0>"
        "<a HREF=https://example.com/1>one</a><map><area href='/2'></map>"
        "<svg><a xlink:href='/3'><set attributeName=href to=/4 /></a></svg>"
        "<script>go()</script>"
    )
    data = b"From: a@b.c\r\nContent-Type: text/html\r\n\r\n" + html.encode()
    shown = _read(tmp_path, "eml", data)["html"].removeprefix(message_worker._HEAD)
    assert "one" in shown
    for gone in ("example.com", "/2", "/3", "/4", "refresh", "script"):
        assert gone not in shown


def test_a_file_too_large_or_not_what_it_says_is_not_shown(tmp_path) -> None:
    assert _read(tmp_path, "eml", _email(), limit=5) == {"too_large": True}
    # Its text fits, and the picture written into it does not.
    assert "cid:logo" in _read(tmp_path, "eml", _email(), limit=100)["html"]
    for file_type in ("msg", "webarchive", "emlx"):
        assert "error" in _read(tmp_path, file_type, b"nothing of the kind")


def test_an_outlook_email_reads_as_the_library_has_it(tmp_path, monkeypatch) -> None:
    class _Properties:
        def __init__(self, content_id: str | None) -> None:
            self.content_id = content_id

        def str_prop_value(self, _: int) -> str | None:
            return self.content_id

    class _Attachment:
        mime_type, file_bytes = "image/png", _PNG

        def __init__(self, name: str, content_id: str | None) -> None:
            self.file_name, self.properties = name, _Properties(content_id)

    class _Recipient:
        name, email_address = "Ben", "ben@example.com"

    class _Message:
        html_body, body = '<img src="cid:logo">', None
        subject, sent_date = "Hi\0\0", None
        sender = "=?utf-8?b?w4FuYQ==?=\r\n\t<ana@example.com>"
        message_headers = MappingProxyType({})
        recipients = (_Recipient(),)
        attachments = (_Attachment("logo.png", "logo"), _Attachment("a.png", None))

    monkeypatch.setattr(message_worker.Message, "load", lambda _: _Message())
    read = _read(tmp_path, "msg", b"x")
    assert 'src="data:image/png;base64,' in read["html"]
    assert (read["subject"], read["sender"]) == ("Hi", "\u00c1na <ana@example.com>")
    assert (read["to"], read["attachments"]) == ("Ben <ben@example.com>", ["a.png"])
