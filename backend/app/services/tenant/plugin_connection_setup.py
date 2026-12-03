"""A community connection's setup, which its plug-in walks the seat through.

A static connection may declare ``setup: {"label": ...}``: once it is made,
its plug-in may have something to ask before it gets going (where a store's
stock goes, which of its fields mean what). The plug-in's ``setup`` hook says
what, and Initiative draws it in its own dialog over the plug-in's settings.
The hook is sent as ``revoke`` is, with the connection and what it holds,
secrets opened, and through the one sender every hook to a plug-in goes
through (:func:`~app.services.marketplace.community_hooks.call_now`):

* **without** ``answers``, it answers the steps to ask now, and the words on
  the last step's button: ``{"steps": [...], "submit": {...}}``, or no steps
  when there is nothing left to set up (:func:`read_setup`);
* **with** ``answers``, ``{key: value}``, it acts on them, and answers ``{}``
  or ``{"refuse": true, "message": {...}}`` as ``after_connect`` refuses
  (:func:`submit_setup`).

Initiative sends back only what the wizard offered: before answers go, the
hook is asked again, and each answer must be a question it asks and one of
that question's options.

Only the seat reaches either, while the connection is made and is the
community's own: the routes take the seat's session, which is also the one
that reads the connection's secrets.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import GuildPluginMessages
from app.db.session import routed_guild_id
from app.models.tenant.guild_plugin import GuildPlugin
from app.schemas.tenant.guild_plugin import (
    CommunityPluginSetupRead,
    PluginSetupOption,
    PluginSetupQuestion,
    PluginSetupStep,
)
from app.services.marketplace import contract, registration_lookup
from app.services.marketplace.registration_lookup import RegistrationSnapshot
from app.services.marketplace.widget_meta import localized_text
from app.services.tenant import guild_plugins as guild_plugins_service
from app.services.tenant import plugin_config as plugin_config_service
from app.services.tenant.plugin_config import PluginConfigError

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_SETUP_OPTIONS",
    "MAX_SETUP_QUESTIONS",
    "MAX_SETUP_STEPS",
    "SetupAnswerError",
    "check_answers",
    "parse_setup",
    "read_setup",
    "submit_setup",
]

# What a setup holds at most, from the contract the plug-in was built against.
#: The most steps one setup asks.
MAX_SETUP_STEPS = contract.cap("setupSteps")
#: The most questions one setup asks, across all its steps.
MAX_SETUP_QUESTIONS = contract.cap("setupQuestions")
#: The most options one question offers.
MAX_SETUP_OPTIONS = contract.cap("setupOptions")
#: The longest a step's title, a label or the last step's button is.
MAX_SETUP_LABEL_LENGTH = contract.cap("textLength")
#: The longest a step's text or a refusal's message is.
MAX_SETUP_TEXT_LENGTH = contract.cap("setupTextLength")
#: The longest a question's key or an option's value is.
MAX_SETUP_VALUE_LENGTH = contract.cap("optionValueLength")


class SetupAnswerError(Exception):
    """The plug-in's answer is not a setup this build draws."""


@dataclass(frozen=True)
class _Call:
    """What one call to the hook needs, read while the session is open."""

    registration: RegistrationSnapshot
    guild_id: int
    install_id: int
    body: dict[str, Any]


async def _prepare(
    session: AsyncSession, plugin: GuildPlugin, connection_id: str
) -> _Call:
    """The hook's body for one made community connection that declares a
    setup: the connection, and the values it holds, typed and managed,
    secrets opened."""
    connection = plugin_config_service.connection_by_id(
        plugin.definition, connection_id
    )
    if plugin_config_service.connection_setup(connection) is None:
        raise PluginConfigError(GuildPluginMessages.SETUP_NOT_FOUND, status_code=404)
    assert connection is not None
    config = dict((plugin.config or {}).get(connection_id) or {})
    secrets = dict(
        (await guild_plugins_service.load_secrets(session, plugin)).get(connection_id)
        or {}
    )
    if not plugin_config_service.is_satisfied(connection, config, secrets):
        raise PluginConfigError(
            GuildPluginMessages.SETUP_NOT_CONNECTED, status_code=409
        )
    guild_id = routed_guild_id(session)
    registration = await registration_lookup.registration_for_definition(
        plugin.definition, listing_uid=plugin.listing_uid
    )
    if registration is None or not registration.live_in(guild_id):
        raise PluginConfigError(GuildPluginMessages.SETUP_NOT_ANSWERED, status_code=502)
    opened = plugin_config_service.decrypt_connection_secrets(secrets)
    return _Call(
        registration=registration,
        guild_id=guild_id,
        install_id=int(plugin.id or 0),
        body={
            "connection": connection_id,
            "values": {
                **plugin_config_service.without_tokens(config),
                **plugin_config_service.without_tokens(opened),
            },
        },
    )


async def _ask(call: _Call, answers: Mapping[str, str] | None = None) -> dict:
    """The hook's answer, as an object. Raises
    :class:`~app.services.tenant.plugin_config.PluginConfigError` when the
    plug-in could not be asked or answered something else."""
    # Imported here: the hook sender reads this module's neighbours.
    from app.services.marketplace import community_hooks
    from app.services.tenant.plugin_connection_flows import HookError

    body = dict(call.body)
    if answers is not None:
        body["answers"] = dict(answers)
    try:
        answered = await community_hooks.call_now(
            "setup",
            public_id=call.registration.public_id,
            base_url=call.registration.base_url,
            guild_id=call.guild_id,
            install_id=call.install_id,
            body=body,
        )
    except HookError as exc:
        logger.warning("plug-in connection: setup failed (%s)", exc)
        raise PluginConfigError(
            GuildPluginMessages.SETUP_NOT_ANSWERED, status_code=502
        ) from exc
    answer = answered.body if answered.body is not None else {}
    if not isinstance(answer, dict):
        logger.warning("plug-in connection: setup answered something else")
        raise PluginConfigError(GuildPluginMessages.SETUP_NOT_ANSWERED, status_code=502)
    return answer


def _text(raw: Any, limit: int, what: str, *, required: bool = True) -> dict | None:
    """Text by language, each at most ``limit`` characters."""
    if raw is None and not required:
        return None
    # Read one character past the limit, so a longer one shows as longer.
    text = localized_text(raw, limit + 1)
    if text is None or any(len(value) > limit for value in text.values()):
        raise SetupAnswerError(f"{what} is not text of at most {limit} characters")
    return text


def _short(value: Any) -> bool:
    """Whether ``value`` is a question's key or an option's value."""
    return isinstance(value, str) and 0 < len(value) <= MAX_SETUP_VALUE_LENGTH


def _list(raw: Any, what: str) -> list:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise SetupAnswerError(f"{what} is not a list")
    return raw


def _question(raw: Any, seen: set[str]) -> PluginSetupQuestion:
    if not isinstance(raw, Mapping):
        raise SetupAnswerError("a question is not an object")
    key = raw.get("key")
    if not _short(key) or key in seen:
        raise SetupAnswerError(f"question key {key!r} is not one key of its own")
    seen.add(key)
    options = _list(raw.get("options"), f"question {key!r} options")
    if not options or len(options) > MAX_SETUP_OPTIONS:
        raise SetupAnswerError(
            f"question {key!r} offers none, or more than {MAX_SETUP_OPTIONS}, options"
        )
    offered: list[PluginSetupOption] = []
    for option in options:
        if not isinstance(option, Mapping):
            raise SetupAnswerError(f"an option of question {key!r} is not an object")
        value = option.get("value")
        if not _short(value) or any(value == other.value for other in offered):
            raise SetupAnswerError(f"question {key!r} offers a value it cannot")
        offered.append(
            PluginSetupOption(
                value=value,
                label=_text(option.get("label"), MAX_SETUP_LABEL_LENGTH, "an option")
                or {},
            )
        )
    suggested = raw.get("value")
    if suggested is not None and suggested not in {one.value for one in offered}:
        raise SetupAnswerError(f"question {key!r} suggests an option it does not offer")
    return PluginSetupQuestion(
        key=key,
        label=_text(raw.get("label"), MAX_SETUP_LABEL_LENGTH, f"question {key!r}")
        or {},
        options=offered,
        value=suggested,
    )


def parse_setup(answer: Mapping[str, Any]) -> CommunityPluginSetupRead:
    """The steps a hook answered without answers, held to this build's limits.
    Raises :class:`SetupAnswerError` for anything it cannot draw."""
    steps = answer.get("steps")
    if not isinstance(steps, list):
        raise SetupAnswerError("steps is not a list")
    if len(steps) > MAX_SETUP_STEPS:
        raise SetupAnswerError(f"more than {MAX_SETUP_STEPS} steps")
    seen: set[str] = set()
    drawn: list[PluginSetupStep] = []
    for step in steps:
        if not isinstance(step, Mapping):
            raise SetupAnswerError("a step is not an object")
        questions = [
            _question(question, seen)
            for question in _list(step.get("questions"), "a step's questions")
        ]
        if len(seen) > MAX_SETUP_QUESTIONS:
            raise SetupAnswerError(f"more than {MAX_SETUP_QUESTIONS} questions")
        drawn.append(
            PluginSetupStep(
                title=_text(step.get("title"), MAX_SETUP_LABEL_LENGTH, "a step") or {},
                text=_text(
                    step.get("text"), MAX_SETUP_TEXT_LENGTH, "a step", required=False
                ),
                questions=questions,
            )
        )
    return CommunityPluginSetupRead(
        steps=drawn,
        submit=_text(answer.get("submit"), MAX_SETUP_LABEL_LENGTH, "submit")
        if drawn
        else None,
    )


async def _offered(call: _Call) -> CommunityPluginSetupRead:
    try:
        return parse_setup(await _ask(call))
    except SetupAnswerError as exc:
        logger.warning("plug-in connection: setup answered no setup (%s)", exc)
        raise PluginConfigError(
            GuildPluginMessages.SETUP_NOT_ANSWERED, status_code=502
        ) from exc


async def read_setup(
    session: AsyncSession, plugin: GuildPlugin, connection_id: str
) -> CommunityPluginSetupRead:
    """What the plug-in asks now about one made community connection, which
    is nothing once it has nothing left to set up."""
    call = await _prepare(session, plugin, connection_id)
    # Nothing is held while the plug-in answers.
    await session.commit()
    return await _offered(call)


def check_answers(
    offered: CommunityPluginSetupRead, answers: Mapping[str, str]
) -> None:
    """Refuse answers the setup does not ask for: a key it does not ask, or a
    value none of its question's options holds."""
    options = {
        question.key: {option.value for option in question.options}
        for step in offered.steps
        for question in step.questions
    }
    if not offered.steps or any(
        value not in options.get(key, ()) for key, value in answers.items()
    ):
        raise PluginConfigError(
            GuildPluginMessages.SETUP_ANSWERS_INVALID, status_code=422
        )


async def submit_setup(
    session: AsyncSession,
    plugin: GuildPlugin,
    connection_id: str,
    answers: Mapping[str, str],
) -> None:
    """Send the seat's answers to the plug-in, once they are held to what it
    asks now. Raises :class:`~app.services.tenant.plugin_config.PluginConfigError`
    with ``SETUP_REFUSED`` and the plug-in's message when it refuses them."""
    call = await _prepare(session, plugin, connection_id)
    await session.commit()
    check_answers(await _offered(call), answers)
    answer = await _ask(call, answers)
    if answer.get("refuse") is True:
        message = _text(
            answer.get("message"), MAX_SETUP_TEXT_LENGTH, "a refusal", required=False
        )
        raise PluginConfigError(
            GuildPluginMessages.SETUP_REFUSED,
            status_code=422,
            params=(
                {"message": json.dumps(message, ensure_ascii=False)}
                if message
                else None
            ),
        )
