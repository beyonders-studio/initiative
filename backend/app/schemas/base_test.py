"""Tests for SanitizedBaseModel."""

from __future__ import annotations

import importlib
import pkgutil
from enum import Enum

import pytest
from fastapi.routing import iter_route_contexts
from pydantic import BaseModel, ValidationError

import app.schemas as schemas_pkg
from app.schemas.base import (
    MAX_PLAIN_TEXT_LENGTH,
    MAX_TITLE_LENGTH,
    RESERVED_SIGILS,
    DocumentedModel,
    RawTextStr,
    RichTextStr,
    SanitizedBaseModel,
    TitleStr,
    sigil_free_fields,
)


class _Color(str, Enum):
    red = "red"
    blue = "blue"


class _Model(SanitizedBaseModel):
    name: str
    display: TitleStr | None = None
    bio: str | None = None
    rich: RichTextStr = ""
    rich_opt: RichTextStr | None = None
    raw: RawTextStr = ""
    raw_opt: RawTextStr | None = None
    count: int = 0
    enabled: bool = False
    color: _Color = _Color.red


def test_plain_text_keeps_the_text_and_drops_the_markup() -> None:
    """Decoding happens before stripping, and once — so nothing that arrives
    encoded (or double-encoded) comes back out live."""
    for raw, expected in (
        # Markup goes, the text inside it stays.
        ("<script>alert(1)</script>hello", "hello"),
        ("<b>bold</b>", "bold"),
        ("before <img src=x onerror=alert(1)> after", "before  after"),
        # Benign characters survive verbatim rather than being entity-encoded
        # (an encoder here renders "&amp;" literally on screen).
        ("Death House Encounter & Planning", "Death House Encounter & Planning"),
        ('5 < 3 is false; she said "hi"', '5 < 3 is false; she said "hi"'),
        ("plain text without html", "plain text without html"),
        # Entities decode to their characters, still as text.
        ("5 &lt; 3 &amp; 2 &gt; 1", "5 < 3 & 2 > 1"),
    ):
        assert _Model(name=raw).name == expected, raw

    for raw, absent in (
        ("before &lt;img src=x onerror=alert(1)&gt; after", ["<img", "onerror"]),
        (
            "&amp;lt;script&amp;gt;alert(1)&amp;lt;/script&amp;gt;",
            ["<script", "alert(1)"],
        ),
        ('<a href="javascript:bad()">link</a>', ["javascript:"]),
    ):
        cleaned = _Model(name=raw).name
        for fragment in absent:
            assert fragment not in cleaned, raw


def test_only_text_is_sanitized_and_opted_out_fields_keep_their_markup() -> None:
    """Enums (as members or values), non-str fields and None are never coerced
    through nh3.clean; an optional str is sanitized when present. The opt-out
    marker is honoured on the field itself and when it is nested inside
    ``Optional[...]``, where field metadata alone does not show it."""
    m = _Model(name="x", color=_Color.blue, count=42, enabled=True, bio=None)
    assert (m.color, m.count, m.enabled, m.bio) == (_Color.blue, 42, True, None)
    assert _Model(name="x", color="red").color is _Color.red
    assert _Model(name="x", bio="<script>x</script>safe").bio == "safe"

    raw = "<script>alert(1)</script><b>x</b> & < >"
    for field in ("rich", "raw", "rich_opt", "raw_opt"):
        assert getattr(_Model(name="x", **{field: raw}), field) == raw, field


def test_plain_text_stops_at_the_cap_and_raw_text_does_not() -> None:
    assert len(_Model(name="x" * MAX_PLAIN_TEXT_LENGTH).name) == MAX_PLAIN_TEXT_LENGTH
    with pytest.raises(ValidationError):
        _Model(name="x" * (MAX_PLAIN_TEXT_LENGTH + 1))
    big = "A" * (MAX_PLAIN_TEXT_LENGTH + 5000)
    assert _Model(name="ok", raw=big).raw == big


def test_title_str_refuses_sigils_and_is_trimmed_and_bounded() -> None:
    """The sigil check runs on the stripped value, not the raw one. A plain str
    field is held to neither title rule: it is bounded by the plain-text cap,
    and only TitleStr fields refuse sigils, which ``sigil_free_fields`` sees
    through Optional."""
    for sigil in sorted(RESERVED_SIGILS):
        with pytest.raises(ValidationError) as exc:
            _Model(name="x", display=f"team {sigil}alpha")
        assert "RESERVED_SIGIL_IN_NAME" in str(exc.value), sigil
    with pytest.raises(ValidationError):
        _Model(name="x", display="a<b>&#35;</b>b")

    m = _Model(name="  x  ", display="  Q3 Report (final) & notes — v2  ")
    assert m.display == "Q3 Report (final) & notes — v2"
    assert m.name == "  x  "
    assert _Model(name="x", display=None).display is None
    # Nothing left once trimmed is no title at all.
    with pytest.raises(ValidationError):
        _Model(name="x", display="   ")
    at = "a" * MAX_TITLE_LENGTH
    assert _Model(name="x", display=at).display == at
    with pytest.raises(ValidationError):
        _Model(name="x", display=at + "a")

    long = "a" * (MAX_TITLE_LENGTH + 1)
    assert _Model(name=long).name == long
    assert _Model(name="Fix #12 for @alice").name == "Fix #12 for @alice"
    assert sigil_free_fields(_Model) == frozenset({"display"})


def test_every_schema_extends_sanitized_base() -> None:
    """Lint: every Pydantic class in app.schemas must extend SanitizedBaseModel.

    Catches the case where a new schema is added that inherits directly from
    pydantic.BaseModel, silently bypassing HTML sanitization on its str fields.
    """
    offenders: list[str] = []
    for module_info in pkgutil.iter_modules(schemas_pkg.__path__):
        if module_info.name.endswith("_test"):
            continue
        module = importlib.import_module(f"app.schemas.{module_info.name}")
        for attr_name in dir(module):
            attr = getattr(module, attr_name)
            if not isinstance(attr, type):
                continue
            if attr in (BaseModel, DocumentedModel, SanitizedBaseModel):
                continue
            if not issubclass(attr, BaseModel):
                continue
            # Skip classes re-exported from elsewhere.
            if not attr.__module__.startswith("app.schemas"):
                continue
            if not issubclass(attr, SanitizedBaseModel):
                offenders.append(f"{attr.__module__}.{attr.__name__}")
    assert not offenders, (
        "These Pydantic classes in app.schemas do not extend SanitizedBaseModel:\n"
        + "\n".join(f"  - {o}" for o in offenders)
        + "\n\nInherit from SanitizedBaseModel (app.schemas.base) instead of"
        " BaseModel so str fields are HTML-sanitized by default."
    )


# Name-shaped fields on a request body. A schema either holds these to
# RESERVED_SIGILS via TitleStr or is listed in _SIGIL_EXEMPT below, so a new
# tool's Create schema cannot quietly join the searched surface without a
# decision being recorded here.
_NAME_FIELDS = frozenset({"name", "title", "label"})

#: Request-body fields deliberately outside the rule, and why.
_SIGIL_EXEMPT: frozenset[str] = frozenset(
    {
        # A file's name starts life as a filename, and a filename may
        # legitimately carry either character.
        "app.schemas.tenant.file.FileCreate.name",
        "app.schemas.tenant.file.FileUpdate.name",
        # Any tool's copy: held in ``tool_copy.duplicate`` to the rule its
        # tool's own name follows, since a file's may carry either.
        "app.schemas.tenant.tool.ToolDuplicateRequest.name",
        # Configuration labels: named by whoever administers the thing, and not
        # written into the search index.
        "app.schemas.ai_settings.AIConnectionCreate.label",
        "app.schemas.ai_settings.AIConnectionUpdate.label",
        # A contact detail's label ("Office", "Mobile") says which detail it
        # is. It may be blank, and only the contact's name is searched.
        "app.schemas.tenant.contact.ContactAddress.label",
        "app.schemas.tenant.contact.ContactEmail.label",
        "app.schemas.tenant.contact.ContactPhone.label",
        "app.schemas.tenant.contact.ContactWebsite.label",
        "app.schemas.platform.api_key.ApiKeyCreateRequest.name",
        # A brand font's name is the font's own, set by whoever administers
        # the community, and not searched.
        "app.schemas.tenant.brand.BrandFont.name",
        "app.schemas.tenant.guild_plugin.CommunityPluginInstall.name",
        "app.schemas.tenant.guild_plugin.CommunityPluginUpdate.name",
        "app.schemas.tenant.initiative.InitiativeRoleCreate.name",
        "app.schemas.tenant.property.PropertyDefinitionCreate.name",
        # A form's question is a property's definition, its wording the name,
        # and a section's heading may be left blank; neither is searched.
        "app.schemas.tenant.property.PropertyDefinitionBase.name",
        "app.schemas.tenant.form.FormSectionDraft.title",
        "app.schemas.tenant.property.PropertyDefinitionUpdate.name",
        "app.schemas.tenant.property.PropertyDefinitionPromote.name",
        "app.schemas.tenant.task_status.TaskStatusCreate.name",
        "app.schemas.tenant.task_status.TaskStatusUpdate.name",
        "app.schemas.tenant.task_type.TaskTypeCreate.name",
        "app.schemas.tenant.task_type.TaskTypeUpdate.name",
        # An email address's name is a DNS label (validate_mail_label): its
        # letters, digits and hyphens hold neither character.
        "app.schemas.tenant.email.EmailAddressWrite.name",
        "app.schemas.tenant.email.InstallEmailAddressWrite.name",
        # An announcement's title is prose an operator writes about the product
        # — never a mention target and never indexed — and a notice about
        # mentions or about issue #123 wants to say so in its title.
        "app.schemas.platform.announcement.AnnouncementWrite.title",
        "app.schemas.platform.announcement.AnnouncementUpdate.title",
    }
)


def _request_body_models() -> set[type[BaseModel]]:
    """Every schema reachable from a route's request body, nested ones included."""
    from fastapi.routing import APIRoute

    from app.main import app as fastapi_app

    found: set[type[BaseModel]] = set()

    def walk(annotation: object) -> None:
        # An optional body (``Model | None``) and a nested field are both
        # unions; follow their arguments as well as the annotation itself.
        for model in (annotation, *getattr(annotation, "__args__", ())):
            if not (isinstance(model, type) and issubclass(model, BaseModel)):
                continue
            if model in found or not model.__module__.startswith("app.schemas"):
                continue
            found.add(model)
            for info in model.model_fields.values():
                walk(info.annotation)

    for route in iter_route_contexts(fastapi_app.routes):
        if isinstance(route.original_route, APIRoute) and route.body_field is not None:
            walk(route.body_field.field_info.annotation)
    return found


def test_request_body_names_are_sigil_free() -> None:
    """Lint: a name/title/label on a request body carries TitleStr or is exempt.

    The rule travels with the schema rather than with each endpoint, so this
    reads the route table back and asks every body shape what it enforces. The
    exemption list decays into fiction if an entry outlives its field.
    """
    models = _request_body_models()
    offenders: list[str] = []
    for model in models:
        enforced = sigil_free_fields(model)
        for field_name in model.model_fields:
            if field_name not in _NAME_FIELDS or field_name in enforced:
                continue
            path = f"{model.__module__}.{model.__name__}.{field_name}"
            if path not in _SIGIL_EXEMPT:
                offenders.append(path)
    assert not offenders, (
        "These request-body name fields are neither TitleStr nor exempt:\n"
        + "\n".join(f"  - {o}" for o in sorted(offenders))
        + "\n\nType the field `TitleStr` (app.schemas.base) so it rejects"
        " RESERVED_SIGILS, or add it to _SIGIL_EXEMPT with the reason."
    )

    live = {
        f"{model.__module__}.{model.__name__}.{field}"
        for model in models
        for field in model.model_fields
        if field in _NAME_FIELDS
    }
    assert not (_SIGIL_EXEMPT - live), (
        "_SIGIL_EXEMPT names fields that no longer reach a request body:\n"
        + "\n".join(f"  - {o}" for o in sorted(_SIGIL_EXEMPT - live))
    )
