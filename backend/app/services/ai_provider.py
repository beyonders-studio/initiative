"""The AI providers: which request shape each speaks, and one call for each.

Two SDKs do the talking: ``anthropic`` for Claude, and ``openai`` for OpenAI
itself (its Responses API) and for every server that speaks the OpenAI Chat
Completions shape (the hosted presets, Ollama, and any custom server). Their
retries, typed errors and usage counts are what this module relies on. What it
adds is the presets, the pinned egress the OpenAI client sends through, the
reading of a reply, and one mapping of the SDKs' errors onto ``AIMessages``.

A connection always names its model; nothing here picks one.

A request through one of the platform's own connections spends the
community's credits (``app.services.tenant.credits``): the most it can use is
reserved before it is sent, and settled to what the reply says it used, each
priced to the tenth above what its tokens come to.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import AsyncIterator, Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import uuid4

import anthropic
import httpx2
import openai
from pydantic import BaseModel, ValidationError

from app.core.errors import CodedError
from app.core.messages import AIMessages
from app.schemas.ai_settings import AIProvider
from app.services.safe_http import PinnedTransport, ResponseTooLargeError
from app.services.tenant import credits
from app.services.webhook_target_url import (
    WebhookTargetUrlError,
    WebhookTargetUrlPrivateError,
)

logger = logging.getLogger(__name__)

_PROVIDER_FAULTS = frozenset(
    {
        AIMessages.PROVIDER_UNAVAILABLE,
        AIMessages.PROVIDER_ERROR,
        AIMessages.OUT_OF_CREDIT,
        AIMessages.SPEND_LIMIT_REACHED,
        AIMessages.RATE_LIMITED,
    }
)

#: The codes that say how a provider answered a connection's request: what a
#: connection's owner reads as its health.
PROVIDER_CODES = _PROVIDER_FAULTS | {
    AIMessages.INVALID_API_KEY,
    AIMessages.INVALID_BASE_URL,
    AIMessages.MODEL_NOT_FOUND,
}

#: How Anthropic begins the message for a spend limit an account set on itself
#: or a workspace (platform.claude.com/docs/en/api/rate-limits). It shares a
#: 400 with a malformed request, so the documented text is what tells it apart.
_SPEND_LIMIT_PREFIX = "You have reached your specified"


class AIRequestError(CodedError):
    """A request for AI work that failed, with the message code and status
    the endpoint answers: a fault on the provider's side is a bad gateway, a
    community with too many requests open is asked to wait, and one whose
    credits don't cover the request is asked for more."""

    def __init__(self, code: str) -> None:
        status = 400
        if code in _PROVIDER_FAULTS:
            status = 502
        elif code == AIMessages.BUSY:
            status = 429
        elif code == AIMessages.NO_CREDITS:
            status = 402
        super().__init__(code, status)


class Shape(str, Enum):
    """The request a provider takes."""

    anthropic = "anthropic"
    responses = "responses"
    chat = "chat"


@dataclass(frozen=True)
class Preset:
    shape: Shape
    #: The provider's own address. Without one, the connection gives it.
    base_url: str | None = None
    #: Where a connection that gives no address is sent.
    default_base_url: str | None = None
    needs_key: bool = True
    #: A server somebody runs. The operator's may be at a private address.
    self_hosted: bool = False


PRESETS: dict[AIProvider, Preset] = {
    AIProvider.anthropic: Preset(Shape.anthropic, "https://api.anthropic.com"),
    AIProvider.openai: Preset(Shape.responses, "https://api.openai.com/v1"),
    AIProvider.gemini: Preset(
        Shape.chat, "https://generativelanguage.googleapis.com/v1beta/openai/"
    ),
    AIProvider.deepseek: Preset(Shape.chat, "https://api.deepseek.com"),
    AIProvider.groq: Preset(Shape.chat, "https://api.groq.com/openai/v1"),
    AIProvider.xai: Preset(Shape.chat, "https://api.x.ai/v1"),
    AIProvider.together: Preset(Shape.chat, "https://api.together.ai/v1"),
    AIProvider.openrouter: Preset(Shape.chat, "https://openrouter.ai/api/v1"),
    AIProvider.ollama: Preset(
        Shape.chat,
        default_base_url="http://localhost:11434",
        needs_key=False,
        self_hosted=True,
    ),
    AIProvider.custom: Preset(Shape.chat, needs_key=False, self_hosted=True),
}

#: Upper bound on a listed catalog, only so a provider response stays a sane
#: payload. An OpenAI-compatible gateway can offer hundreds of models, so this
#: has to sit well above any real catalog; when it does trim, the list is
#: incomplete and callers must not read absence from it as "no such model".
MODEL_LIST_CAP = 1000

#: The largest reply read from an OpenAI-compatible server, a model list
#: included. The answers asked for here are a few kilobytes.
MAX_REPLY_BYTES = 8 * 1024 * 1024

#: AI requests one community may have open at once, in one process. A slow
#: provider holds each for up to its job's timeout; the rest of the server is
#: not held with them.
CALLS_PER_COMMUNITY = 4
_in_flight: dict[int, int] = {}

#: The platform AI's rates are credits per this many tokens.
_RATED_PER = 1_000_000

#: What a reply used: its input (not read from the provider's cache), its
#: cached input and its output, in tokens, as the package's AI meter names
#: them.
type Used = dict[str, int]


def allow_private(provider: AIProvider, scope: str) -> bool:
    """Whether a connection may reach a private address: only the operator's
    connection to a server somebody runs. Server-computed, never from request
    input."""
    return scope == "platform" and PRESETS[provider].self_hosted


def uses_base_url(provider: AIProvider) -> bool:
    """Whether the connection gives the address, rather than the preset."""
    return PRESETS[provider].base_url is None


def needs_key(provider: AIProvider) -> bool:
    return PRESETS[provider].needs_key


def _endpoint(provider: AIProvider, base_url: str | None) -> str:
    preset = PRESETS[provider]
    if preset.base_url is not None:
        return preset.base_url
    base_url = base_url or preset.default_base_url
    if not base_url:
        raise AIRequestError(AIMessages.INVALID_BASE_URL)
    url = base_url.rstrip("/")
    # Ollama answers the OpenAI shape under /v1, beside its own API.
    if provider == AIProvider.ollama and not url.endswith("/v1"):
        url += "/v1"
    return url


@dataclass(frozen=True)
class Target:
    """Where one request goes, with what."""

    provider: AIProvider
    model: str | None
    api_key: str | None
    base_url: str | None
    allow_private: bool
    #: Whether a request spends the community's credits: one through the
    #: platform's own connection does, one through the community's never.
    spends: bool = False


def _check(target: Target) -> None:
    """Refuse a request its connection cannot make."""
    if needs_key(target.provider) and not target.api_key:
        raise AIRequestError(AIMessages.NOT_CONFIGURED)


@dataclass(frozen=True)
class Job:
    """What one kind of request asks of the model."""

    purpose: str
    #: Room for the answer, and for the thinking of a model that thinks first.
    max_tokens: int
    timeout: float
    #: Whether its answer is kept for the same prompt asked again: a summary,
    #: whose answer should not change while what it reads does not.
    kept: bool = False


@dataclass(frozen=True)
class Prompt:
    """What one request sends, in the order it is sent: the job's fixed
    instructions, the data it shares with other requests, and what this one
    asks. A provider that caches a prompt's beginning reads the first two
    from its cache; only ``shared`` is marked for one, since that is where
    the reuse is, so data no other request sends goes in ``ask``."""

    system: str
    ask: str
    shared: str = ""

    @property
    def user(self) -> str:
        """The user message, for a shape that takes it as one text."""
        return f"{self.shared}\n{self.ask}" if self.shared else self.ask

    def cache_key(self) -> str:
        """What names the shared beginning, for a provider that routes
        requests sharing one to the same cache."""
        return hashlib.sha256(f"{self.system}\0{self.shared}".encode()).hexdigest()[:32]


def _anthropic_client(target: Target, timeout: float) -> anthropic.AsyncAnthropic:
    # The key and the address are always given: without them the SDK would
    # look for its own in the server's environment.
    return anthropic.AsyncAnthropic(
        api_key=target.api_key,
        base_url=PRESETS[AIProvider.anthropic].base_url,
        timeout=timeout,
    )


def _openai_client(target: Target, timeout: float) -> openai.AsyncOpenAI:
    return openai.AsyncOpenAI(
        # A server with no key still needs a value here; it is not checked.
        api_key=target.api_key or "none",
        base_url=_endpoint(target.provider, target.base_url),
        timeout=timeout,
        # A hosted service's retries are worth waiting for; a server somebody
        # runs answers the same way the second time.
        max_retries=0 if PRESETS[target.provider].self_hosted else 2,
        default_headers={"User-Agent": "Initiative"},
        http_client=httpx2.AsyncClient(
            timeout=timeout,
            follow_redirects=False,
            transport=PinnedTransport(
                allow_private=target.allow_private, max_bytes=MAX_REPLY_BYTES
            ),
        ),
    )


def _failure_code(exc: BaseException, provider: AIProvider, *, sent_key: bool) -> str:
    """The message code for a request to ``provider`` that raised. What the
    provider named is logged, not returned."""
    cause = exc.__cause__ or exc.__context__
    if isinstance(exc, (WebhookTargetUrlError, WebhookTargetUrlPrivateError)) or (
        isinstance(cause, (WebhookTargetUrlError, WebhookTargetUrlPrivateError))
    ):
        return AIMessages.INVALID_BASE_URL
    if isinstance(cause, ResponseTooLargeError):
        logger.warning("AI provider %s answered past the size bound", provider.value)
        return AIMessages.PROVIDER_ERROR
    status = getattr(exc, "status_code", None)
    logger.warning(
        "AI provider %s failed: %s %s",
        provider.value,
        status if status is not None else type(exc).__name__,
        _error_kind(exc),
    )
    if isinstance(exc, (anthropic.AuthenticationError, openai.AuthenticationError)):
        return AIMessages.INVALID_API_KEY if sent_key else AIMessages.PROVIDER_ERROR
    error = _error_body(exc)
    # Anthropic answers 402 for billing; OpenAI names an exhausted balance.
    if status == 402 or error.get("code") == "credit_balance_exhausted":
        return AIMessages.OUT_OF_CREDIT
    details = error.get("details")
    if (
        isinstance(details, dict)
        and details.get("error_code") == "enforced_spend_limit_reached"
    ) or str(error.get("message", "")).startswith(_SPEND_LIMIT_PREFIX):
        return AIMessages.SPEND_LIMIT_REACHED
    if isinstance(exc, (anthropic.RateLimitError, openai.RateLimitError)):
        return AIMessages.RATE_LIMITED
    if isinstance(exc, (anthropic.NotFoundError, openai.NotFoundError)):
        return AIMessages.MODEL_NOT_FOUND
    if isinstance(exc, (anthropic.APIConnectionError, openai.APIConnectionError)):
        return AIMessages.PROVIDER_UNAVAILABLE
    return AIMessages.PROVIDER_ERROR


def _error_body(exc: BaseException) -> dict:
    """The error object a provider answered with, if any."""
    body = getattr(exc, "body", None)
    error = body.get("error", body) if isinstance(body, dict) else None
    return error if isinstance(error, dict) else {}


def _error_kind(exc: BaseException) -> str:
    """The kind of error a provider named (its ``type`` or ``code``), if any."""
    error = _error_body(exc)
    for key in ("type", "code", "status"):
        kind = error.get(key)
        if isinstance(kind, (str, int)) and str(kind):
            return str(kind)[:64]
    return ""


def _used(input_tokens: int, cached: int, output: int) -> Used:
    return {"input": input_tokens, "cached_input": cached, "output": output}


def _log_usage(target: Target, job: Job, guild_id: int | None, used: Used) -> None:
    logger.info(
        "AI usage community=%s provider=%s model=%s purpose=%s "
        "input=%d output=%d cached=%d",
        guild_id,
        target.provider.value,
        target.model,
        job.purpose,
        used.get("input", 0),
        used.get("output", 0),
        used.get("cached_input", 0),
    )


def _sent_bytes(prompt: Prompt, schema: dict | None) -> int:
    """The most input tokens a request can be: the UTF-8 bytes of everything
    it sends. A byte-level tokenizer makes no more tokens than bytes."""
    sent = sum(
        len(part.encode()) for part in (prompt.system, prompt.shared, prompt.ask)
    )
    if schema is not None:
        sent += len(json.dumps(schema).encode())
    return sent


@dataclass(frozen=True)
class _Spend:
    reservation: credits.Reservation
    rates: Mapping[str, Decimal]


async def _reserve(
    target: Target,
    job: Job,
    prompt: Prompt,
    guild_id: int | None,
    schema: dict | None = None,
) -> _Spend | None:
    """Reserve the most a request through the platform's connection can use:
    the bytes it sends as input, and the job's room to answer. Nothing spends
    for the community's own connection, without billing, or for a model the
    package rates neither by name nor by default."""
    if not target.spends or guild_id is None or not credits.metered():
        return None
    rates = await credits.platform_rates(target.model or "")
    if rates is None:
        return None
    units = _used(_sent_bytes(prompt, schema), 0, job.max_tokens)
    try:
        reservation = await credits.reserve(
            guild_id,
            spender=credits.PLATFORM_SPENDER,
            key=uuid4().hex,
            units=units,
            credits=credits.credits_for(units, rates, per=_RATED_PER),
        )
    except credits.NoCredits as exc:
        raise AIRequestError(AIMessages.NO_CREDITS) from exc
    return _Spend(reservation, rates)


async def _settle(spend: _Spend | None, used: Used) -> None:
    """Settle a reservation to what the reply used, or to nothing for a
    request that failed. Never fails the request: one left unsettled stays
    charged at what it reserved."""
    if spend is None:
        return
    try:
        await credits.settle(
            spend.reservation,
            units=used,
            credits=credits.credits_for(used, spend.rates, per=_RATED_PER),
        )
    except Exception:
        logger.exception("AI credits: spend %s not settled", spend.reservation.id)


def _anthropic_used(usage: Any) -> Used:
    # Its input counts neither what was read from the cache nor written to it.
    return _used(
        usage.input_tokens + (usage.cache_creation_input_tokens or 0),
        usage.cache_read_input_tokens or 0,
        usage.output_tokens,
    )


def _responses_used(usage: Any) -> Used:
    # Its input counts what was read from the cache too.
    if not usage:
        return _used(0, 0, 0)
    cached = usage.input_tokens_details.cached_tokens or 0
    return _used(usage.input_tokens - cached, cached, usage.output_tokens)


def _chat_used(usage: Any) -> Used:
    if not usage:
        return _used(0, 0, 0)
    details = usage.prompt_tokens_details
    cached = (details.cached_tokens if details else None) or 0
    return _used(usage.prompt_tokens - cached, cached, usage.completion_tokens)


def _anthropic_params(target: Target, job: Job, prompt: Prompt) -> dict[str, Any]:
    """A Messages request, its shared part marked for the cache: the 5-minute
    one, which the next request sharing it refreshes."""
    content: Any = prompt.ask
    if prompt.shared:
        content = [
            {
                "type": "text",
                "text": prompt.shared,
                "cache_control": {"type": "ephemeral"},
            },
            {"type": "text", "text": prompt.ask},
        ]
    return {
        "model": target.model or "",
        "max_tokens": job.max_tokens,
        "system": prompt.system,
        "messages": [{"role": "user", "content": content}],
    }


def _responses_params(target: Target, job: Job, prompt: Prompt) -> dict[str, Any]:
    """A Responses request. OpenAI caches a long beginning by itself; the key
    sends the requests that share one to the same cache."""
    params: dict[str, Any] = {
        "model": target.model or "",
        "instructions": prompt.system,
        "input": prompt.user,
        "max_output_tokens": job.max_tokens,
        "store": False,
    }
    if prompt.shared:
        params["prompt_cache_key"] = prompt.cache_key()
    return params


def _chat_params(target: Target, job: Job, prompt: Prompt) -> dict[str, Any]:
    """A Chat Completions request. The servers that speak it differ in what
    else they take, so it carries nothing else."""
    return {
        "model": target.model or "",
        "messages": [
            {"role": "system", "content": prompt.system},
            {"role": "user", "content": prompt.user},
        ],
        "max_tokens": job.max_tokens,
    }


async def _anthropic_text(
    target: Target, job: Job, prompt: Prompt, schema: dict | None
) -> tuple[str, Used]:
    params = _anthropic_params(target, job, prompt)
    if schema is not None:
        params["output_config"] = {"format": {"type": "json_schema", "schema": schema}}
    async with _anthropic_client(target, job.timeout) as client:
        reply = await client.messages.create(**params)
    # A model that thinks first answers with thinking blocks before the text.
    text = "".join(b.text for b in reply.content if b.type == "text")
    return text, _anthropic_used(reply.usage)


async def _responses_text(
    target: Target, job: Job, prompt: Prompt, schema: dict | None
) -> tuple[str, Used]:
    params = _responses_params(target, job, prompt)
    if schema is not None:
        params["text"] = {
            "format": {
                "type": "json_schema",
                "name": "answer",
                "schema": schema,
                "strict": True,
            }
        }
    async with _openai_client(target, job.timeout) as client:
        reply = await client.responses.create(**params)
    return reply.output_text, _responses_used(reply.usage)


async def _chat_text(
    target: Target, job: Job, prompt: Prompt, schema: dict | None
) -> tuple[str, Used]:
    # The servers that speak this shape differ in the structured output they
    # take, so a schema is asked for in the prompt, and checked on the way out.
    async with _openai_client(target, job.timeout) as client:
        reply = await client.chat.completions.create(
            **_chat_params(target, job, prompt)
        )
    return reply.choices[0].message.content or "", _chat_used(reply.usage)


_SENDERS: dict[Shape, Callable[..., Any]] = {
    Shape.anthropic: _anthropic_text,
    Shape.responses: _responses_text,
    Shape.chat: _chat_text,
}


async def _send(
    target: Target,
    job: Job,
    prompt: Prompt,
    guild_id: int | None,
    schema: dict | None = None,
) -> str:
    _check(target)
    if not target.model:
        raise AIRequestError(AIMessages.MODEL_REQUIRED)
    send = _SENDERS[PRESETS[target.provider].shape]
    with _slot(guild_id):
        spend = await _reserve(target, job, prompt, guild_id, schema)
        try:
            text, used = await _sent(send, target, job, prompt, schema)
        except BaseException:
            await _settle(spend, {})
            raise
        await _settle(spend, used)
    _log_usage(target, job, guild_id, used)
    return text


@contextmanager
def _slot(guild_id: int | None) -> Generator[None]:
    """Hold one of the community's open requests, or refuse when it has
    none left."""
    if guild_id is None:
        yield
        return
    if _in_flight.get(guild_id, 0) >= CALLS_PER_COMMUNITY:
        raise AIRequestError(AIMessages.BUSY)
    _in_flight[guild_id] = _in_flight.get(guild_id, 0) + 1
    try:
        yield
    finally:
        _in_flight[guild_id] -= 1
        if not _in_flight[guild_id]:
            del _in_flight[guild_id]


async def _sent(
    send: Callable[..., Any],
    target: Target,
    job: Job,
    prompt: Prompt,
    schema: dict | None,
) -> tuple[str, Used]:
    try:
        try:
            text, used = await send(target, job, prompt, schema)
        except anthropic.BadRequestError, openai.BadRequestError:
            if schema is None:
                raise
            # A model that takes no schema still answers one the prompt asks
            # for, and the answer is checked either way.
            text, used = await send(target, job, prompt, None)
    except AIRequestError:
        raise
    except Exception as exc:
        raise AIRequestError(
            _failure_code(exc, target.provider, sent_key=bool(target.api_key))
        ) from exc
    return text, used


async def complete_text(
    target: Target, job: Job, prompt: Prompt, *, guild_id: int | None
) -> str:
    """The model's answer to ``prompt``, as text."""
    return (await _send(target, job, prompt, guild_id)).strip()


async def complete_json[Answer: BaseModel](
    target: Target,
    job: Job,
    prompt: Prompt,
    answer: type[Answer],
    *,
    guild_id: int | None,
) -> Answer:
    """The model's answer to ``prompt`` as an ``answer``. The prompt asks for
    the JSON shape; a provider that takes a schema is given it too. An answer
    that does not fit is asked for once more."""
    schema = answer.model_json_schema()
    for attempt in (1, 2):
        text = await _send(target, job, prompt, guild_id, schema)
        try:
            return answer.model_validate_json(_json_object(text))
        except ValidationError:
            if attempt == 2:
                raise AIRequestError(AIMessages.PROVIDER_ERROR) from None
    raise AssertionError("unreachable")


@dataclass
class _Read:
    """What a streamed reply said beside its text: what it used, and whether
    the provider stopped it short, out of room to write."""

    used: Used = field(default_factory=dict)
    cut: bool = False


async def _anthropic_stream(
    target: Target, job: Job, prompt: Prompt, read: _Read
) -> AsyncIterator[str]:
    async with (
        _anthropic_client(target, job.timeout) as client,
        client.messages.stream(**_anthropic_params(target, job, prompt)) as stream,
    ):
        # Only the text: a model that thinks first streams that apart.
        async for text in stream.text_stream:
            yield text
        final = await stream.get_final_message()
        read.used.update(_anthropic_used(final.usage))
        read.cut = final.stop_reason == "max_tokens"


async def _responses_stream(
    target: Target, job: Job, prompt: Prompt, read: _Read
) -> AsyncIterator[str]:
    async with _openai_client(target, job.timeout) as client:
        stream = await client.responses.create(
            **_responses_params(target, job, prompt), stream=True
        )
        async for event in stream:
            if event.type == "response.output_text.delta":
                yield event.delta
            elif event.type in ("response.completed", "response.incomplete"):
                read.cut = event.type == "response.incomplete"
                if event.response.usage:
                    read.used.update(_responses_used(event.response.usage))
            elif event.type in ("response.failed", "error"):
                raise AIRequestError(AIMessages.PROVIDER_ERROR)


async def _chat_stream(
    target: Target, job: Job, prompt: Prompt, read: _Read
) -> AsyncIterator[str]:
    async with _openai_client(target, job.timeout) as client:
        stream = await client.chat.completions.create(
            **_chat_params(target, job, prompt),
            stream=True,
            # The counts come on a last chunk of their own.
            stream_options={"include_usage": True},
        )
        async for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content
            if chunk.choices and chunk.choices[0].finish_reason == "length":
                read.cut = True
            if chunk.usage:
                read.used.update(_chat_used(chunk.usage))


_STREAMERS: dict[Shape, Callable[..., AsyncIterator[str]]] = {
    Shape.anthropic: _anthropic_stream,
    Shape.responses: _responses_stream,
    Shape.chat: _chat_stream,
}


async def stream_text(
    target: Target, job: Job, prompt: Prompt, *, guild_id: int | None
) -> AsyncIterator[str]:
    """The model's answer to ``prompt``, as it is written. The community's
    request is held open until the answer ends or the reader stops reading.

    A reader that stops before the provider's counts arrive is charged for
    what was sent and what was written by then, each at most its bytes, and
    the output at most the job's ``max_tokens``. An answer the provider cut
    short, out of room, is charged as written and then ends in
    ``ANSWER_CUT_SHORT``, so nothing takes it for a whole one.
    """
    _check(target)
    if not target.model:
        raise AIRequestError(AIMessages.MODEL_REQUIRED)
    stream = _STREAMERS[PRESETS[target.provider].shape]
    read = _Read()
    written = 0
    failed = False
    with _slot(guild_id):
        spend = await _reserve(target, job, prompt, guild_id)
        try:
            async for text in stream(target, job, prompt, read):
                written += len(text.encode())
                yield text
        except AIRequestError:
            failed = True
            raise
        except Exception as exc:
            failed = True
            raise AIRequestError(
                _failure_code(exc, target.provider, sent_key=bool(target.api_key))
            ) from exc
        finally:
            used = read.used
            if failed:
                used = {}
            elif not used:
                used = _used(_sent_bytes(prompt, None), 0, min(written, job.max_tokens))
            await _settle(spend, used)
    _log_usage(target, job, guild_id, used)
    if read.cut:
        raise AIRequestError(AIMessages.ANSWER_CUT_SHORT)


def _json_object(text: str) -> str:
    """The outermost JSON object in ``text``, past any words around it."""
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if start != -1 and end > start else text


async def list_models(target: Target) -> list[str]:
    """The models the provider offers this connection, sorted by name."""
    _check(target)
    timeout = 10.0
    try:
        ids: list[str] = []
        if PRESETS[target.provider].shape is Shape.anthropic:
            async with _anthropic_client(target, timeout) as client:
                async for model in client.models.list(limit=MODEL_LIST_CAP):
                    ids.append(model.id)
                    if len(ids) == MODEL_LIST_CAP:
                        break
        else:
            async with _openai_client(target, timeout) as client:
                async for model in client.models.list():
                    ids.append(model.id)
                    if len(ids) == MODEL_LIST_CAP:
                        break
    except AIRequestError:
        raise
    except Exception as exc:
        raise AIRequestError(
            _failure_code(exc, target.provider, sent_key=bool(target.api_key))
        ) from exc
    return sorted(ids)
