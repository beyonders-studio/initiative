"""The two identity types, with and without an installed plug-in's boundary.

For a person both are ``int``, schema and all, the schema marked with what
each names. Under an install's boundary they read references in its input
phase, stay ``int`` in its handler phase, and write markers (or the
community's known reference) in its response phase.
"""

from __future__ import annotations

from typing import Annotated, Any

import pytest
from pydantic import BaseModel, ValidationError
from pydantic_core import PydanticSerializationError

from app.core.config import settings
from app.core.identity_boundary import (
    LEXICAL_MENTIONS,
    MARKDOWN_MENTIONS,
    UNKNOWN_REFERENCE_ERROR,
    UPLOAD_PATH,
    BoundaryPhase,
    GuildId,
    InstallBoundary,
    PersonId,
    admit_install,
    boundary_scope,
    current_install_boundary,
)
from app.core.messages import PluginMessages
from app.db.guild_standing import named_ref_candidates
from app.models.platform.identity_ref import IdentityEntity
from app.schemas.platform.user import UserPublic

_GUILD = 7
_INSTALL = 3
_PERSON_REF = "uplu_person-one"
_OTHER_REF = "uplu_person-two"
_GUILD_REF = "gplu_the-community"


class _Payload(BaseModel):
    guild_id: GuildId
    owner: PersonId
    helpers: list[PersonId] = []
    reviewer: PersonId | None = None


class _Plain(BaseModel):
    guild_id: int
    owner: int
    helpers: list[int] = []
    reviewer: int | None = None


def _boundary(**overrides) -> InstallBoundary:
    values = {
        "guild_id": _GUILD,
        "install_id": _INSTALL,
        "guild_ref": _GUILD_REF,
        "named": {
            _PERSON_REF: (IdentityEntity.user, 11),
            _OTHER_REF: (IdentityEntity.user, 12),
            _GUILD_REF: (IdentityEntity.guild, _GUILD),
        },
    }
    values.update(overrides)
    return InstallBoundary(**values)


def _errors(exc: ValidationError) -> list[tuple[str, str]]:
    return [(e["type"], e["msg"]) for e in exc.errors()]


# ---------------------------------------------------------------------------
# A person
# ---------------------------------------------------------------------------


def test_for_a_person_both_types_are_marked_integers():
    """The published schema is the plain integer one, marked with what each
    names; a person reads and writes integers, an open slot without an install
    is a person, and an install is admitted only inside a slot, which closes
    with the request."""
    for mode in ("validation", "serialization"):
        ours = _Payload.model_json_schema(mode=mode)
        plain = _Plain.model_json_schema(mode=mode)
        properties = ours["properties"]
        for schema, identity in (
            (properties["guild_id"], "community"),
            (properties["owner"], "person"),
            (properties["helpers"]["items"], "person"),
            (properties["reviewer"]["anyOf"][0], "person"),
        ):
            assert schema.pop("x-identity") == identity, mode
        ours.pop("title")
        plain.pop("title")
        assert ours == plain, mode

    payload = _Payload.model_validate(
        {"guild_id": 7, "owner": "11", "helpers": [12], "reviewer": None}
    )
    assert payload.owner == 11
    assert payload.model_dump(mode="json") == {
        "guild_id": 7,
        "owner": 11,
        "helpers": [12],
        "reviewer": None,
    }

    with boundary_scope():
        assert current_install_boundary() is None
        payload = _Payload(guild_id=7, owner=11)
        assert payload.model_dump(mode="json")["owner"] == 11

    with pytest.raises(RuntimeError):
        admit_install(_boundary())

    with boundary_scope():
        admit_install(_boundary())
        assert current_install_boundary() is not None
    assert current_install_boundary() is None


# ---------------------------------------------------------------------------
# An install's input
# ---------------------------------------------------------------------------


def test_an_install_s_references_resolve_and_nothing_else_does():
    """References resolve to the rows they name; anything but a resolved
    reference is refused, and a community reference names only the routed
    community."""
    with boundary_scope():
        admit_install(_boundary())
        payload = _Payload.model_validate(
            {
                "guild_id": _GUILD_REF,
                "owner": _PERSON_REF,
                "helpers": [_OTHER_REF, _PERSON_REF],
                "reviewer": _OTHER_REF,
            }
        )
        assert (
            payload.guild_id,
            payload.owner,
            payload.helpers,
            payload.reviewer,
        ) == (_GUILD, 11, [12, 11], 12)

        for field, value in (
            ("owner", 11),
            ("owner", "11"),
            ("owner", "uplu_nobody-here"),
            ("owner", _GUILD_REF),
            ("guild_id", _GUILD),
            ("guild_id", _PERSON_REF),
        ):
            body = {"guild_id": _GUILD_REF, "owner": _PERSON_REF}
            body[field] = value
            with pytest.raises(ValidationError) as caught:
                _Payload.model_validate(body)
            assert _errors(caught.value) == [
                (UNKNOWN_REFERENCE_ERROR, PluginMessages.REFERENCE_UNKNOWN)
            ], (field, value)

    named = {_GUILD_REF: (IdentityEntity.guild, _GUILD + 1)}
    with boundary_scope():
        admit_install(_boundary(named=named))
        with pytest.raises(ValidationError):
            _Payload.model_validate({"guild_id": _GUILD_REF, "owner": 1})


# ---------------------------------------------------------------------------
# An install's handler and response
# ---------------------------------------------------------------------------


def test_the_handler_works_in_row_ids_and_the_response_in_markers():
    """The response carries markers and the known community reference; an
    unnamed community is marked for minting, and no other community may be
    named. Each request has its own nonce."""
    with boundary_scope():
        boundary = _boundary()
        admit_install(boundary)
        boundary.phase = BoundaryPhase.handler
        payload = _Payload.model_validate({"guild_id": _GUILD, "owner": 11})
        assert payload.model_dump(mode="json")["owner"] == 11
        assert boundary.wanted == set()

        boundary.phase = BoundaryPhase.response
        dumped = _Payload(guild_id=_GUILD, owner=11, helpers=[12]).model_dump(
            mode="json"
        )
    assert dumped["guild_id"] == _GUILD_REF
    assert dumped["owner"] == f"{boundary.nonce}:u:11"
    assert dumped["helpers"] == [f"{boundary.nonce}:u:12"]
    assert dumped["reviewer"] is None
    assert boundary.wanted == {(IdentityEntity.user, 11), (IdentityEntity.user, 12)}

    with boundary_scope():
        boundary = _boundary(guild_ref=None)
        admit_install(boundary)
        boundary.phase = BoundaryPhase.response
        dumped = _Payload(guild_id=_GUILD, owner=11).model_dump(mode="json")
        with pytest.raises(PydanticSerializationError):
            _Payload(guild_id=_GUILD + 1, owner=11).model_dump(mode="json")
    assert dumped["guild_id"] == f"{boundary.nonce}:g:{_GUILD}"
    assert (IdentityEntity.guild, _GUILD) in boundary.wanted

    assert _boundary().nonce != _boundary().nonce


# ---------------------------------------------------------------------------
# Mentions
# ---------------------------------------------------------------------------


class _Body(BaseModel):
    text: Annotated[str, MARKDOWN_MENTIONS]
    state: Annotated[dict[str, Any], LEXICAL_MENTIONS] = {}


def _mention(person: int | str | None, name: str) -> dict[str, Any]:
    return {
        "type": "mention",
        "mentionUserId": person,
        "mentionName": name,
        "text": name,
    }


_PICTURE = f"/uploads/{_GUILD}/pasted-ab12.png?size=small"
_FILE = f"https://initiative.example/uploads/{_GUILD}/notes.pdf#page=2"
_ELSEWHERE = f"https://pictures.example/uploads/{_GUILD}/logo.png?v=2"


@pytest.fixture
def own_origin(monkeypatch):
    """This deployment is served at ``initiative.example``."""
    monkeypatch.setattr(settings, "APP_URL", "https://initiative.example")


def _image(src: str) -> dict[str, Any]:
    return {"type": "image", "src": src, "altText": "chart", "width": 640}


def _shown(text: str, picture: str, file: str) -> dict[str, Any]:
    """A body mentioning somebody, showing a stored picture and file, and a
    linked picture from another site."""
    elsewhere = f"[![logo]({_ELSEWHERE})]({_ELSEWHERE})"
    return {
        "text": f"{text} ![chart]({picture}) [notes.pdf]({file}) {elsewhere}",
        "state": {
            "root": {
                "children": [
                    _mention(11, ""),
                    _image(picture),
                    {"type": "link", "url": file, "children": []},
                    _image(_ELSEWHERE),
                ]
            }
        },
    }


class _Files(BaseModel):
    picture: Annotated[str, UPLOAD_PATH]
    file: Annotated[str | None, UPLOAD_PATH] = None
    cover: Annotated[str | None, UPLOAD_PATH] = None
    missing: Annotated[str | None, UPLOAD_PATH] = None


def test_a_person_s_mention_is_stored_by_id_and_their_files_pass_through():
    """A mention of somebody without an account keeps the name it has."""
    body = _Body.model_validate(
        {
            "text": "@[Ada](11), @[Bo]() on #task[Fix it](3)",
            "state": {
                "root": {"children": [_mention(11, "Ada"), _mention(None, "Bo")]}
            },
        }
    )
    assert body.text == "@[](11), @[Bo]() on #task[Fix it](3)"
    assert body.state == {
        "root": {"children": [_mention(11, ""), _mention(None, "Bo")]}
    }

    shown = _shown("@[](11) on #task[Fix it](3)", _PICTURE, _FILE)
    assert _Body.model_validate(shown).model_dump(mode="json") == shown


def test_an_install_s_mention_is_stored_by_row_id_or_refused():
    with boundary_scope():
        admit_install(_boundary(members=frozenset({11})))
        body = _Body.model_validate(
            {
                "text": f"@[anyone]({_PERSON_REF}) on #task[Fix it](3)",
                "state": {"root": _mention(_PERSON_REF, "anyone")},
            }
        )
        assert body.text == "@[](11) on #task[Fix it](3)"
        assert body.state == {"root": _mention(11, "")}

        # A mention of nobody named here.
        for named in ("11", "uplu_nobody-here", _GUILD_REF, _OTHER_REF):
            for refused in (
                {"text": f"@[Ada]({named})"},
                {"text": "", "state": {"root": _mention(named, "Ada")}},
            ):
                with pytest.raises(ValidationError) as caught:
                    _Body.model_validate(refused)
                assert _errors(caught.value) == [
                    (UNKNOWN_REFERENCE_ERROR, PluginMessages.REFERENCE_UNKNOWN)
                ], refused


def test_an_install_reads_a_mention_and_no_stored_file_s_path(own_origin):
    body = _Body.model_validate(_shown("@[](11)", _PICTURE, _FILE))
    files = _Files(picture=_PICTURE, file=_FILE, cover=_ELSEWHERE)
    shown = {"picture": _PICTURE, "file": _FILE, "cover": _ELSEWHERE, "missing": None}
    assert files.model_dump(mode="json") == shown
    with boundary_scope():
        boundary = _boundary()
        admit_install(boundary)
        boundary.phase = BoundaryPhase.response
        dumped = body.model_dump(mode="json")
        dumped_files = files.model_dump(mode="json")
    expected = _shown(f"@[]({boundary.nonce}:u:11)", "", "")
    expected["state"]["root"]["children"][0]["mentionUserId"] = f"{boundary.nonce}:u:11"
    assert dumped == expected
    # A stored file reads as an empty string; one elsewhere is kept.
    assert dumped_files == shown | {"picture": "", "file": ""}


# ---------------------------------------------------------------------------
# What the standing statement is asked about
# ---------------------------------------------------------------------------


def test_only_plugin_references_are_candidates():
    assert named_ref_candidates(
        [
            _PERSON_REF,
            _PERSON_REF,
            _GUILD_REF,
            "ubil_billing-person",
            "ucli_session-subject",
            "uplu_" + "x" * 80,
            "plain text",
            "42",
        ]
    ) == sorted({_PERSON_REF, _GUILD_REF})


# ---------------------------------------------------------------------------
# A person, as an install receives them
# ---------------------------------------------------------------------------


_ADA = UserPublic(
    id=11,
    username="ada",
    discriminator=1234,
    display_name="Ada Lovelace",
    avatar_url="https://pictures.example/ada.png",
)


def test_a_person_reaches_an_install_by_reference_and_by_name_under_members_read():
    """A person reads a person whole."""
    for reads_names, names in (
        (
            True,
            {"username": "ada", "discriminator": 1234, "display_name": "Ada Lovelace"},
        ),
        (False, {}),
    ):
        with boundary_scope():
            boundary = _boundary(reads_names=reads_names)
            admit_install(boundary)
            boundary.phase = BoundaryPhase.response
            dumped = _ADA.model_dump(mode="json")
        assert dumped == {"id": f"{boundary.nonce}:u:11", **names}, reads_names

    dumped = _ADA.model_dump(mode="json")
    assert dumped["id"] == 11
    assert dumped["avatar_url"] == "https://pictures.example/ada.png"
