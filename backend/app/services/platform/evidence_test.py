"""Taking a person's files in: held to their stream, and stripped of where a
picture was taken before anything is kept."""

from __future__ import annotations

import hashlib
import io
import struct

import pytest
from PIL import Image

from app.core.intake import IMAGE_TYPES, EvidencePolicy, IntakeStream, meta
from app.core.messages import EvidenceMessages
from app.services.platform import evidence
from app.services.platform.evidence import EvidenceRefused, IncomingFile

POLICY = meta(IntakeStream.support).evidence


def _exif(located: bool) -> bytes:
    exif = Image.Exif()
    exif[0x010F] = "Camera"
    exif[0x0110] = "A model name long enough to be stored apart from its entry"
    if located:
        gps = exif.get_ifd(0x8825)
        gps[1] = "N"
        gps[2] = (51.0, 30.0, 0.0)
    return exif.tobytes()


def picture(*, located: bool = False, fmt: str = "JPEG") -> bytes:
    image = Image.new("RGB", (8, 8), "red")
    out = io.BytesIO()
    image.save(out, fmt, exif=_exif(located))
    return out.getvalue()


def animation(*, located: bool, fmt: str) -> bytes:
    frames = [Image.new("RGB", (8, 8), colour) for colour in ("red", "green", "blue")]
    out = io.BytesIO()
    frames[0].save(
        out,
        fmt,
        save_all=True,
        append_images=frames[1:],
        duration=[100, 200, 300],
        loop=0,
        exif=_exif(located),
        **({"lossless": True} if fmt == "WEBP" else {}),
    )
    return out.getvalue()


def test_a_picture_keeps_nothing_of_where_it_was_taken():
    """Only the location goes, from the bytes themselves: the picture is not
    re-encoded, the rest of what it says stays, and the hash is of what is
    kept."""
    for fmt, content_type in (
        ("JPEG", "image/jpeg"),
        ("PNG", "image/png"),
        ("WEBP", "image/webp"),
    ):
        sent = picture(located=True, fmt=fmt)
        (kept,) = evidence.prepare([IncomingFile("holiday.jpg", sent)], POLICY)
        assert kept.content_type == content_type, fmt
        assert kept.sha256 == hashlib.sha256(kept.data).hexdigest(), fmt
        assert len(kept.data) == len(sent), fmt
        with (
            Image.open(io.BytesIO(kept.data)) as after,
            Image.open(io.BytesIO(sent)) as before,
        ):
            assert after.tobytes() == before.tobytes(), fmt
            exif = after.getexif()
            assert 0x8825 not in exif, fmt
            assert exif.get(0x010F) == "Camera", fmt
            assert exif.get(0x0110).startswith("A model name"), fmt
        degrees = [
            d
            for d in (
                b"\x00\x00\x00\x33\x00\x00\x00\x01",
                b"\x33\x00\x00\x00\x01\x00\x00\x00",
            )
            if d in sent
        ]
        assert degrees, fmt
        assert all(d not in kept.data for d in degrees), fmt

    data = picture()
    (kept,) = evidence.prepare([IncomingFile("a.jpg", data)], POLICY)
    assert kept.data == data


def _frames(data: bytes) -> list[tuple[bytes, object]]:
    with Image.open(io.BytesIO(data)) as image:
        seen = []
        for frame in range(image.n_frames):
            image.seek(frame)
            seen.append(
                (
                    image.convert("RGB").tobytes(),
                    image.info.get("duration", image.info.get("timestamp")),
                )
            )
        return seen


def test_an_animation_keeps_every_frame_and_its_timing():
    for fmt in ("PNG", "WEBP"):
        sent = animation(located=True, fmt=fmt)
        (kept,) = evidence.prepare([IncomingFile("a", sent)], POLICY)
        with Image.open(io.BytesIO(kept.data)) as after:
            assert 0x8825 not in after.getexif(), fmt
        frames = _frames(kept.data)
        assert len(frames) == 3, fmt
        assert frames == _frames(sent), fmt


def test_what_a_stream_will_not_take_is_refused_by_name():
    unreadable = bytearray(picture(located=True))
    # Point the location directory past the end of its block.
    at = unreadable.index(b"Exif\x00\x00") + 6
    order = "<" if unreadable[at : at + 2] == b"II" else ">"
    ifd0 = at + struct.unpack_from(order + "I", unreadable, at + 4)[0]
    for i in range(struct.unpack_from(order + "H", unreadable, ifd0)[0]):
        entry = ifd0 + 2 + 12 * i
        if struct.unpack_from(order + "H", unreadable, entry)[0] == 0x8825:
            struct.pack_into(order + "I", unreadable, entry + 8, 0xFFFFFF)

    for files, policy, code in (
        (
            [IncomingFile("a.jpg", bytes(unreadable))],
            POLICY,
            EvidenceMessages.UNREADABLE,
        ),
        # A file is what its bytes say, not what it is called.
        (
            [IncomingFile("photo.jpg", b"#!/bin/sh\necho hi\n" + b"\x00" * 64)],
            EvidencePolicy(5, 1024, IMAGE_TYPES),
            EvidenceMessages.TYPE_NOT_ALLOWED,
        ),
        ([IncomingFile("a.jpg", b"")], POLICY, EvidenceMessages.EMPTY),
        (
            [IncomingFile(f"{n}.jpg", picture()) for n in range(6)],
            POLICY,
            EvidenceMessages.TOO_MANY,
        ),
        (
            [IncomingFile("a.jpg", picture())],
            EvidencePolicy(1, 10, IMAGE_TYPES),
            EvidenceMessages.TOO_LARGE,
        ),
        (
            [IncomingFile("a.jpg", picture())],
            EvidencePolicy(0, 0, frozenset()),
            EvidenceMessages.NOT_TAKEN,
        ),
    ):
        with pytest.raises(EvidenceRefused) as refused:
            evidence.prepare(files, policy)
        assert refused.value.code == code, code


def test_a_name_is_shown_cleaned():
    for given, shown in (
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\scan.pdf", "C: Users me scan.pdf"),
        ("bad\x00name\n.txt", "bad name .txt"),
        ("", "attachment"),
        (None, "attachment"),
        ("x" * 300 + ".png", "x" * 196 + ".png"),
    ):
        got = evidence.clean_name(given)
        assert got == shown, (given, got)
