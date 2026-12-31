"""Unit tests for the attachments service helpers."""


def test_upload_names_are_read_made_and_shown():
    import re

    from app.services.tenant.attachments import (
        display_filename,
        new_upload_filename,
        upload_urls_in_markdown,
    )

    # A description's pictures are read out of its markdown.
    text = (
        "Before ![a](/uploads/9/task-abc_1.png) and "
        "![b](https://example.com/uploads/9/task-def.jpg), "
        "a link [c](/uploads/9/doc.pdf) and /api/v1/uploads-nope"
    )
    assert upload_urls_in_markdown(text) == {
        "/uploads/9/task-abc_1.png",
        "/uploads/9/task-def.jpg",
        "/uploads/9/doc.pdf",
    }
    assert upload_urls_in_markdown(None) == set()

    # A new upload name is random and keeps its extension.
    for extension, prefix, shape in [
        (".pdf", "", r"[0-9a-f]{32}\.pdf"),
        ("pdf", "", r"[0-9a-f]{32}\.pdf"),
        ("", "", r"[0-9a-f]{32}"),
        (".png", "pasted-", r"pasted-[0-9a-f]{32}\.png"),
    ]:
        name = new_upload_filename(extension, prefix=prefix)
        assert re.fullmatch(shape, name), (extension, prefix, name)

    # A file name is kept as it can be shown.
    for name, shown in [
        ("report\u202egnp.exe", "reportgnp.exe"),
        ("  notes.txt. ", "notes.txt"),
        ("\u200b", None),
        ("a" * 300 + ".pdf", "a" * 251 + ".pdf"),
    ]:
        assert display_filename(name) == shown, name


def _zip_of(*names: str) -> bytes:
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            archive.writestr(name, "hello")
    return buffer.getvalue()


def test_an_upload_s_type_is_read_from_its_bytes_and_a_program_is_refused():
    import io
    import plistlib

    import docx

    from app.services.tenant.attachments import RefusedFileTypeError, validate_file

    word = io.BytesIO()
    docx.Document().save(word)
    html = b"<!doctype html><html><body>x</body></html>"
    for case, content, filename, expected in [
        ("pdf", b"%PDF-1.4 body", "report.pdf", ("application/pdf", ".pdf")),
        # Plain text takes the kind of text its name says.
        ("markdown", b"# Title\n\nSome text\n", "notes.md", ("text/markdown", ".md")),
        # A package libmagic reads only as bytes is an Office file when it
        # holds one.
        (
            "office-package",
            word.getvalue(),
            "brief.docx",
            (
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ".docx",
            ),
        ),
        # The bytes win over a name they contradict.
        ("html-named-pdf", html, "invoice.pdf", ("text/html", ".html")),
        (
            "zip-named-docx",
            _zip_of("notes.txt"),
            "brief.docx",
            ("application/zip", ".zip"),
        ),
        ("csv", b"a,b\n1,2\n3,4\n", "totals.csv", ("text/csv", ".csv")),
        ("json", b'{"a": [1, 2]}', "data.json", ("application/json", ".json")),
        # A format the registry doesn't name is still taken, and stored
        # without an extension of its own.
        (
            "unknown",
            b"\x00\x01\x02\x03" * 64,
            "dump.bin",
            ("application/octet-stream", ""),
        ),
        # A format whose bytes borrow a family's is named by its name, within
        # what its bytes may read as.
        (
            "pdf-named-ai",
            b"%PDF-1.6\n" + b"\x00" * 64,
            "logo.ai",
            ("application/illustrator", ".ai"),
        ),
        (
            "zip-named-sketch",
            _zip_of("document.json"),
            "poster.sketch",
            ("application/x-sketch", ".sketch"),
        ),
        (
            "zip-named-pages",
            _zip_of("Index/Document.iwa"),
            "Minutes.pages",
            ("application/vnd.apple.pages", ".pages"),
        ),
        (
            "zip-named-numbers",
            _zip_of("Index/Document.iwa"),
            "Budget.numbers",
            ("application/vnd.apple.numbers", ".numbers"),
        ),
        (
            "zip-named-key",
            _zip_of("Index/Document.iwa"),
            "Pitch.key",
            ("application/vnd.apple.keynote", ".key"),
        ),
        # A private key is text, not a Keynote file.
        (
            "text-named-key",
            b"-----BEGIN NOTHING-----\nabc\n",
            "server.key",
            ("text/plain", ".txt"),
        ),
        (
            "text-named-py",
            b"import os\nprint(os.name)\n",
            "build.py",
            ("text/x-python", ".py"),
        ),
        (
            "c-like-named-go",
            b"package main\n\nfunc main() {}\n",
            "main.go",
            ("text/x-go", ".go"),
        ),
        (
            "tiff-named-dng",
            b"II*\x00\x08\x00\x00\x00" + b"\x00" * 64,
            "shot.dng",
            ("image/x-adobe-dng", ".dng"),
        ),
        (
            "message",
            b"Received: from a by b\r\nFrom: a@example.com\r\nSubject: Hi\r\n\r\nHi\r\n",
            "hello.eml",
            ("message/rfc822", ".eml"),
        ),
        # A message whose headers say less is still one by its name.
        (
            "message-read-as-html",
            b"DKIM-Signature: v=1\r\nFrom: a@example.com\r\n\r\n" + html,
            "hello.eml",
            ("message/rfc822", ".eml"),
        ),
        (
            "outlook-message",
            bytes.fromhex("d0cf11e0a1b11ae1")
            + b"\x00" * 16
            + bytes.fromhex("3e000300feff0900")
            + b"\x00" * 1000,
            "hello.msg",
            ("application/vnd.ms-outlook", ".msg"),
        ),
        (
            "saved-page",
            b"From: <Saved by Blink>\r\nSubject: x\r\n\r\n--b--\r\n",
            "page.mht",
            ("multipart/related", ".mht"),
        ),
        *(
            (
                f"webarchive-{fmt.name}",
                plistlib.dumps({"WebMainResource": {"WebResourceData": html}}, fmt=fmt),
                "hello.webarchive",
                ("application/x-webarchive", ".webarchive"),
            )
            for fmt in (plistlib.FMT_BINARY, plistlib.FMT_XML)
        ),
        (
            "apple-mail",
            b"40\nFrom: a@example.com\r\n\r\nHi\r\n",
            "1.emlx",
            ("application/x-emlx", ".emlx"),
        ),
        (
            "mailbox",
            b"From a@example.com Thu Dec 31 10:00:00 2026\nFrom: a@example.com\n\nHi\n",
            "Inbox.mbox",
            ("application/mbox", ".mbox"),
        ),
        (
            "outlook-mailbox",
            b"!BDN\x00\x00\x00\x00SM\x17\x00" + b"\x00" * 600,
            "archive.pst",
            ("application/vnd.ms-outlook-pst", ".pst"),
        ),
        # ... and never past it: an HTML page named as script is still HTML.
        ("html-named-js", html, "app.js", ("text/html", ".html")),
        # A format its bytes name is that format whatever it is called.
        (
            "psd-by-bytes",
            b"8BPS\x00\x01"
            + b"\x00" * 6
            + b"\x00\x03\x00\x00\x01\x00\x00\x00\x01\x00\x00\x08\x00\x03"
            + b"\x00" * 64,
            "poster.bin",
            ("image/vnd.adobe.photoshop", ".psd"),
        ),
    ]:
        got = validate_file(content, filename)
        assert got == expected, (case, got)

    # A program is refused whatever it is named.
    accepted = []
    for case, content, filename in [
        (
            "program-named-pdf",
            b"MZ\x90\x00" + b"\x00" * 60 + b"PE\x00\x00",
            "invoice.pdf",
        ),
        (
            "program-named-webarchive",
            b"MZ\x90\x00" + b"\x00" * 60 + b"PE\x00\x00",
            "invoice.webarchive",
        ),
        (
            "linux-program",
            b"\x7fELF\x02\x01\x01" + b"\x00" * 9 + b"\x02\x00>\x00" + b"\x00" * 64,
            "run",
        ),
        ("script", b"echo hello\n", "setup.sh"),
        ("shell-script-named-txt", b"#!/bin/sh\necho hello\n", "notes.txt"),
        ("batch-file-named-txt", b"@echo off\r\necho hello\r\n", "notes.txt"),
        ("trailing-dot-and-space", b"echo hello\n", "setup.bat. "),
        ("hidden-character", b"echo hello\n", "setup.b\u200bat"),
        (
            "android-app",
            _zip_of("AndroidManifest.xml", "classes.dex"),
            "photos.zip",
        ),
    ]:
        try:
            validate_file(content, filename)
        except RefusedFileTypeError:
            continue
        accepted.append(case)
    assert not accepted, accepted
