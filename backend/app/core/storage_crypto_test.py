"""The stored-object format: pure functions, no store and no database."""

import os
import random

import pytest

from app.core import storage_crypto
from app.core.storage_crypto import (
    HEADER_SIZE,
    MAGIC,
    Sealer,
    StorageCryptoError,
    decrypt_range,
    encrypt,
    new_header,
    parse_header,
    plaintext_range,
    unwrap,
)

KEY = os.urandom(32)
GUILD = 7
CHUNK = 16


def _read(stored: bytes, *, guild_id: int = GUILD, key: bytes = KEY, rng=None):
    header = parse_header(stored)
    assert header is not None
    dek = unwrap(header, key, guild_id=guild_id)
    start, end = rng if rng else (0, header.length - 1)
    first, last = (
        (start // header.chunk_size, end // header.chunk_size)
        if header.length
        else (0, 0)
    )
    lo, hi = header.chunk_span(first)[0], header.chunk_span(last)[1]
    return b"".join(
        decrypt_range(
            [stored[lo:hi]],
            header,
            dek,
            guild_id=guild_id,
            first=first,
            last=last,
            start=start,
            end=end,
        )
    )


def test_an_object_reads_back_whole_and_any_range_only_its_bytes():
    """An object stored in the clear has no header."""
    for size in (0, 1, CHUNK - 1, CHUNK, CHUNK + 1, 3 * CHUNK + 5):
        plaintext = os.urandom(size)
        stored = encrypt(plaintext, KEY, guild_id=GUILD, generation=1, chunk_size=CHUNK)
        assert stored.startswith(MAGIC), size
        assert _read(stored) == plaintext, size

    plaintext = os.urandom(10 * CHUNK + 3)
    stored = encrypt(plaintext, KEY, guild_id=GUILD, generation=1, chunk_size=CHUNK)
    picker = random.Random(5)
    for _ in range(200):
        start = picker.randrange(len(plaintext))
        end = picker.randrange(start, len(plaintext))
        assert _read(stored, rng=(start, end)) == plaintext[start : end + 1]

    assert parse_header(b"%PDF-1.7 and the rest of a document" * 4) is None
    assert parse_header(b"") is None


def test_pieces_of_any_size_seal_the_same_object_and_no_more_than_promised():
    plaintext = os.urandom(5 * CHUNK + 7)
    header, dek = new_header(
        KEY, guild_id=GUILD, length=len(plaintext), generation=1, chunk_size=CHUNK
    )
    sealer = Sealer(header, dek, guild_id=GUILD)
    out = bytearray(header.pack())
    for at in range(0, len(plaintext), 5):
        out += sealer.feed(plaintext[at : at + 5])
    assert sealer.done
    assert sealer.feed(b"") == b""
    assert _read(bytes(out)) == plaintext

    header, dek = new_header(
        KEY, guild_id=GUILD, length=4, generation=1, chunk_size=CHUNK
    )
    with pytest.raises(StorageCryptoError):
        Sealer(header, dek, guild_id=GUILD).feed(b"12345")


def test_an_altered_cut_short_or_foreign_object_does_not_open():
    """An altered chunk does not decrypt; an altered header does not unwrap (a
    reader told the object is shorter learns nothing); another community
    cannot open it; a cut-short object is noticed."""
    stored = encrypt(
        os.urandom(3 * CHUNK), KEY, guild_id=GUILD, generation=1, chunk_size=CHUNK
    )
    altered = bytearray(stored)
    altered[HEADER_SIZE + CHUNK + 20] ^= 1
    with pytest.raises(StorageCryptoError):
        _read(bytes(altered))

    altered = bytearray(stored)
    # The length field.
    altered[8 + 7] ^= 1
    with pytest.raises(StorageCryptoError):
        _read(bytes(altered))

    with pytest.raises(StorageCryptoError):
        _read(stored, guild_id=GUILD + 1)

    header = parse_header(stored)
    assert header is not None
    dek = unwrap(header, KEY, guild_id=GUILD)
    with pytest.raises(StorageCryptoError):
        b"".join(
            decrypt_range(
                [stored[HEADER_SIZE:-5]],
                header,
                dek,
                guild_id=GUILD,
                first=0,
                last=header.chunk_count - 1,
                start=0,
                end=header.length - 1,
            )
        )


def test_ranges_are_read_as_the_store_reads_them():
    parsed = parse_header(encrypt(b"y" * 100, KEY, guild_id=GUILD, generation=1))
    assert parsed is not None
    for header, wanted in (
        (None, None),
        ("bytes=0-9", (0, 9)),
        ("bytes=90-", (90, 99)),
        ("bytes=-10", (90, 99)),
        ("bytes=50-500", (50, 99)),
        # Past the end, or nothing asked: served whole, as the store would.
        ("bytes=100-", None),
        ("bytes=-0", None),
    ):
        assert plaintext_range(parsed, header) == wanted, header

    # An empty object has no range.
    empty = parse_header(encrypt(b"", KEY, guild_id=GUILD, generation=1))
    assert empty is not None
    assert plaintext_range(empty, "bytes=0-5") is None


def test_sealing_the_same_chunk_twice_never_repeats_a_nonce():
    """A part retried after its first write landed is sealed again: under a
    fresh nonce each time, whatever bytes the retry carries."""
    header, dek = new_header(
        KEY, guild_id=GUILD, length=CHUNK, generation=1, chunk_size=CHUNK
    )
    first = storage_crypto.seal_chunk(
        header, dek, guild_id=GUILD, index=0, plaintext=b"a" * CHUNK
    )
    again = storage_crypto.seal_chunk(
        header, dek, guild_id=GUILD, index=0, plaintext=b"b" * CHUNK
    )
    nonce = storage_crypto.NONCE_LEN
    assert first[:nonce] != again[:nonce]
    assert (
        storage_crypto.open_chunk(header, dek, guild_id=GUILD, index=0, sealed=again)
        == b"b" * CHUNK
    )
