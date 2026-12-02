"""AI work on a task or a file, on the connection the community resolves to.

The request path itself (each shape, the pinned egress, the errors) is
``ai_provider_test``; this covers what generation asks for and what it makes
of the answer.
"""

import json
from collections import OrderedDict
from unittest.mock import patch

import httpx2
import pytest

from app.core.messages import AIMessages
from app.schemas.ai_generation import AIWriteAction, AIWriteRequest
from app.schemas.ai_settings import AIProvider, ConnectionScope, ResolvedAISettings
from app.services import ai_generation, ai_provider, safe_http
from app.services.ai_context import TaskContext
from app.services.ai_provider import AIRequestError


class _Task:
    def __init__(self, title: str = "Ship it", description: str = "Do the thing"):
        self.title = title
        self.description = description


class _User:
    locale = "en"


@pytest.fixture(autouse=True)
def recorded(monkeypatch) -> list[dict]:
    """What was recorded as sent; and no answer kept by another test."""
    told: list[dict] = []

    async def record_request(session, **kwargs):
        told.append(kwargs)

    monkeypatch.setattr(ai_generation, "record_request", record_request)
    monkeypatch.setattr(ai_generation, "_kept", OrderedDict())
    return told


def _resolving_to(monkeypatch, **overrides) -> list[tuple]:
    """Resolve to one connection, and keep what is written of its health."""
    resolved = ResolvedAISettings(
        **{
            "enabled": True,
            "provider": AIProvider.groq,
            "api_key": "test-key",
            "model": "m",
            "scope": ConnectionScope.community,
            "connection_id": 3,
            "source": "community",
            **overrides,
        }
    )
    health: list[tuple] = []

    async def resolve(*args, **kwargs):
        return resolved

    async def record_health(*args):
        health.append(args)

    monkeypatch.setattr(ai_generation, "resolve_ai_settings", resolve)
    monkeypatch.setattr(ai_generation, "record_health", record_health)
    return health


async def test_a_checklist_is_asked_for_as_json_and_tidied(monkeypatch):
    sent: list[dict] = []
    answer = {"items": [" Book the hall ", "", "x" * 300]}

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append(json.loads(request.content))
        return httpx2.Response(
            200,
            json={
                "id": "c1",
                "object": "chat.completion",
                "created": 0,
                "model": "m",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": json.dumps(answer)},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    monkeypatch.setattr(
        ai_provider,
        "PinnedTransport",
        lambda *, allow_private, max_bytes: safe_http.PinnedTransport(
            allow_private=allow_private,
            max_bytes=max_bytes,
            inner=httpx2.MockTransport(handler),
        ),
    )
    health = _resolving_to(monkeypatch)
    context = TaskContext('{"task":{"title":"Ship it"}}', 2, 5)

    async def read_task(*args, **kwargs):
        return context

    monkeypatch.setattr(ai_generation, "task_context", read_task)

    with patch(
        "app.services.webhook_target_url.socket.getaddrinfo",
        return_value=[(2, 0, 0, "", ("93.184.216.34", 0))],
    ):
        steps, told = await ai_generation.generate_checklist(None, _User(), 1, _Task())
        answer = {"description": "Done."}
        await ai_generation.generate_description(None, _User(), 1, _Task())

    assert steps[0] == "Book the hall"
    assert len(steps) == 2 and steps[1].endswith("...")
    assert told is context
    (system, data), (_, described) = (
        [m["content"] for m in body["messages"]] for body in sent
    )
    # The instructions and the task come first, the same for every job about
    # it, so a provider can read them from its cache; what to write follows.
    assert system == sent[1]["messages"][0]["content"]
    assert data.startswith(f"<context>{context.data}</context>\n")
    assert described.startswith(f"<context>{context.data}</context>\n")
    assert '{"items":' in data and '{"description":' in described
    # The connection answered, so it is well.
    assert health == [(ConnectionScope.community, 3, 1, None)] * 2


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"enabled": False, "provider": None}, AIMessages.NOT_ENABLED),
        ({"enabled": False, "api_key": None}, AIMessages.NOT_CONFIGURED),
    ],
)
async def test_a_connection_that_cannot_answer_says_why(monkeypatch, overrides, code):
    _resolving_to(monkeypatch, **overrides)
    with pytest.raises(AIRequestError) as refused:
        await ai_generation.generate_description(None, _User(), 1, _Task())
    assert refused.value.code == code


def _streaming(monkeypatch, *pieces: str, then: str | None = None) -> list[tuple]:
    """Answer with ``pieces`` as they are written, then fail with ``then``;
    keep the prompts asked."""
    asked: list[tuple] = []

    async def stream_text(target, job, prompt, *, guild_id):
        asked.append(prompt)
        for piece in pieces:
            yield piece
        if then:
            raise AIRequestError(then)

    monkeypatch.setattr(ai_provider, "stream_text", stream_text)
    return asked


async def _summary(monkeypatch, markdown: str, fresh: bool = False) -> list[dict]:
    monkeypatch.setattr(ai_generation, "editor_markdown", lambda *a, **k: markdown)
    lines = await ai_generation.summarize(
        None,
        _User(),
        1,
        title="Notes",
        content={"root": {}},
        target_type="file",
        target_id=5,
        initiative_id=2,
        fresh=fresh,
    )
    return [json.loads(line) async for line in lines]


async def test_a_summary_streams_as_it_is_written_and_is_kept(monkeypatch, recorded):
    """Asked again of the same document on the same connection, it is told
    again with nothing sent or recorded; asked fresh, or of another
    connection or another server behind it, it is written again."""
    health = _resolving_to(monkeypatch)
    asked = _streaming(monkeypatch, "A ", "summary")

    assert await _summary(monkeypatch, "The rota") == [
        {"text": "A "},
        {"text": "summary"},
    ]
    assert "The rota" in asked[0].ask
    assert health == [(ConnectionScope.community, 3, 1, None)]
    assert [r["purpose"] for r in recorded] == ["summary"]

    assert await _summary(monkeypatch, "The rota") == [{"text": "A summary"}]
    assert (len(asked), len(recorded), len(health)) == (1, 1, 1)

    await _summary(monkeypatch, "The rota", fresh=True)
    _resolving_to(monkeypatch, connection_id=4)
    await _summary(monkeypatch, "The rota")
    _resolving_to(monkeypatch, connection_id=4, base_url="https://other.example/v1")
    await _summary(monkeypatch, "The rota")
    assert len(asked) == 4


async def test_a_long_document_is_summarized_as_far_as_it_fits(monkeypatch):
    _resolving_to(monkeypatch)
    asked = _streaming(monkeypatch, "Short")
    monkeypatch.setattr(ai_generation, "_SUMMARY_BUDGET", 10)

    lines = await _summary(monkeypatch, "a" * 30 + "\n\n" + "b" * 50)

    # It ends where the first paragraph does, a third of the way in.
    assert lines == [{"cut": {"percent": 36}}, {"text": "Short"}]
    data = asked[0].ask
    assert "Only the beginning" in data.split("</file>")[1]
    assert "b" not in data.split("<content>")[1].split("</content>")[0]


async def test_a_failure_says_why_before_or_part_way(monkeypatch):
    health = _resolving_to(monkeypatch)

    _streaming(monkeypatch, then=AIMessages.RATE_LIMITED)
    with pytest.raises(AIRequestError) as refused:
        await _summary(monkeypatch, "The rota")
    assert refused.value.code == AIMessages.RATE_LIMITED

    # Once text has gone out, the lines end with the code instead.
    _streaming(monkeypatch, "A ", then=AIMessages.RATE_LIMITED)
    assert await _summary(monkeypatch, "The rota") == [
        {"text": "A "},
        {"error": AIMessages.RATE_LIMITED},
    ]
    assert [code for *_, code in health] == [AIMessages.RATE_LIMITED] * 2
    # Neither was kept: asked again, it is sent again.
    asked = _streaming(monkeypatch, "Whole.")
    assert await _summary(monkeypatch, "The rota") == [{"text": "Whole."}]
    assert len(asked) == 1


async def test_an_empty_document_is_not_sent(monkeypatch):
    _resolving_to(monkeypatch)
    with pytest.raises(AIRequestError) as refused:
        await _summary(monkeypatch, "  ")
    assert refused.value.code == AIMessages.DOCUMENT_EMPTY


async def test_writing_help_sends_the_selection_whole_and_trims_around_it(
    monkeypatch, recorded
):
    _resolving_to(monkeypatch)
    asked = _streaming(monkeypatch, "Shorter.")
    monkeypatch.setattr(ai_generation, "_WRITING_BUDGET", 5)

    def write(text: str):
        request = AIWriteRequest(
            action=AIWriteAction.shorten,
            text=text,
            before="a" * 20 + "<end of before>",
            after="<start of after>" + "b" * 20,
        )
        return ai_generation.write(None, _User(), 1, request)

    lines = await write("The rota")
    assert [json.loads(line) async for line in lines] == [{"text": "Shorter."}]
    # Twenty characters, less the selection's eight, shared from either side
    # of it: the six nearest it on each.
    data = asked[0].ask
    assert "\nThe rota\n" in data
    assert "\nefore&gt;\n</before>" in data and "<after>\n&lt;start\n" in data
    assert recorded == [
        {"user": recorded[0]["user"], "guild_id": 1, "purpose": "writing"}
    ]

    # A selection that does not fit is refused before anything is recorded.
    with pytest.raises(AIRequestError) as refused:
        await write("x" * 21)
    assert refused.value.code == AIMessages.SELECTION_TOO_LONG
    assert len(recorded) == 1


async def test_a_summary_of_changes_sends_only_their_difference(monkeypatch, recorded):
    """The lines that changed, with a few around them, and who saved the
    versions between; two versions that read the same send nothing."""
    _resolving_to(monkeypatch)
    asked = _streaming(monkeypatch, "Step two changed.")
    monkeypatch.setattr(ai_generation, "editor_markdown", lambda c, **k: c["md"])

    async def names(session, ids):
        return {7: "Sam", 8: "Alex"}

    monkeypatch.setattr(ai_generation, "names", names)
    steps = "\n".join(f"Step {n}" for n in range(1, 10))

    async def changes(after: str) -> list[dict]:
        lines = await ai_generation.summarize_changes(
            None,
            _User(),
            1,
            before={"md": steps},
            after={"md": after},
            editors=[8, 7],
            target_type="file",
            target_id=5,
            initiative_id=2,
        )
        return [json.loads(line) async for line in lines]

    assert await changes(steps.replace("Step 5", "Step five")) == [
        {"text": "Step two changed."}
    ]
    data = asked[0].ask
    assert "<editors>Alex, Sam</editors>" in data
    assert "\n-Step 5\n+Step five\n" in data
    # Two lines either side of the change, and nothing further off.
    assert " Step 3" in data and " Step 7" in data
    assert "Step 1" not in data and "Step 9" not in data
    assert recorded[0] == {
        "user": recorded[0]["user"],
        "guild_id": 1,
        "purpose": "change_summary",
        "target_type": "file",
        "target_id": 5,
        "initiative_id": 2,
    }

    with pytest.raises(AIRequestError) as refused:
        await changes(steps)
    assert refused.value.code == AIMessages.NOTHING_CHANGED
