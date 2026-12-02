"""Content leaving for an AI provider reaching the audit log.

The disclosure is the request, not the reply, so the record is written and
committed before the call goes out. What it carries is which thing was sent,
what it was sent for, and which connection carried it — never a word of the
text itself.
"""

from __future__ import annotations

import json

import pytest
from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.messages import AIMessages
from app.core.user_display import handle_of
from app.db import post_commit
from app.models.platform.guild import CommunityRole
from app.schemas.ai_settings import AIProvider, ConnectionScope, ResolvedAISettings
from app.services import ai_generation, ai_provider
from app.services.ai_context import TaskContext
from app.testing import (
    create_file,
    create_resource_grant,
    create_task,
    create_wiki,
    create_wiki_page,
    emitted,
    lexical_body,
)

CONNECTION_ID = 41


def _wire_ai(monkeypatch) -> None:
    """A resolved connection for the endpoint's own look at the settings."""
    resolved = ResolvedAISettings(
        enabled=True,
        provider=AIProvider.openai,
        api_key="sk-not-a-real-key",
        model="gpt-4o-mini",
        scope=ConnectionScope.platform,
        connection_id=CONNECTION_ID,
        source="platform",
    )

    async def _resolve(session, guild_id=None, **kwargs):
        return resolved

    monkeypatch.setattr(ai_generation, "resolve_ai_settings", _resolve)


async def test_a_checklist_request_records_what_carried_it(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch, capfd
):
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    task = await create_task(session, a.project, title="Ship it")
    _wire_ai(monkeypatch)

    async def _generate(*args, **kwargs):
        return ["Step one"], TaskContext("{}", 0, 0)

    monkeypatch.setattr(ai_generation, "generate_checklist", _generate)
    capfd.readouterr()

    response = await client.post(
        a.g(f"/tasks/{task.id}/ai/checklist"), headers=a.headers
    )
    assert response.status_code == 200, response.text

    (row,) = emitted(capfd, AuditEventType.AI_REQUEST_SENT)
    assert row["actor_user_id"] == a.user.id
    assert row["guild_id"] == a.guild.id
    assert row["target"] == {"type": "task", "id": task.id}
    assert row["detail"] == {
        "purpose": "checklist",
        "initiative_id": a.initiative.id,
        "scope": "platform",
        "connection_id": CONNECTION_ID,
        "provider": "openai",
    }
    assert "Ship it" not in json.dumps(row)


async def test_a_description_request_records_its_own_purpose(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch, capfd
):
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    task = await create_task(session, a.project)
    _wire_ai(monkeypatch)

    async def _generate(*args, **kwargs):
        return "A description", TaskContext("{}", 0, 0)

    monkeypatch.setattr(ai_generation, "generate_description", _generate)
    capfd.readouterr()

    response = await client.post(
        a.g(f"/tasks/{task.id}/ai/description"), headers=a.headers
    )
    assert response.status_code == 200, response.text

    (row,) = emitted(capfd, AuditEventType.AI_REQUEST_SENT)
    assert row["detail"]["purpose"] == "description"
    assert row["target"] == {"type": "task", "id": task.id}


@pytest.mark.parametrize("kind", ["file", "wiki_page"])
async def test_a_summary_records_the_document_it_sent(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch, capfd, kind
):
    """Asked again, the kept summary is told with nothing sent, so nothing
    more is recorded; asked for a fresh one, it is written again."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    content = lexical_body("The rota is sorted for March.")
    if kind == "file":
        document = await create_file(session, a.initiative, a.user, content=content)
        path = f"/files/{document.id}/ai/summary"
    else:
        wiki = await create_wiki(session, a.initiative, a.user)
        document = await create_wiki_page(session, wiki, a.user, content=content)
        path = f"/wiki-pages/{document.id}/ai/summary"
    _wire_ai(monkeypatch)
    sent: list = []

    async def stream_text(target, job, prompt, *, guild_id):
        sent.append(prompt)
        yield "A summary"

    monkeypatch.setattr(ai_provider, "stream_text", stream_text)
    capfd.readouterr()

    for _ in range(2):
        response = await client.post(a.g(path), headers=a.headers)
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("application/jsonl")
        assert response.text == '{"text":"A summary"}\n'
    assert len(sent) == 1
    (row,) = emitted(capfd, AuditEventType.AI_REQUEST_SENT)
    assert row["actor_user_id"] == a.user.id
    assert row["target"] == {"type": kind, "id": document.id}
    assert row["detail"]["purpose"] == "summary"
    assert row["detail"]["initiative_id"] == a.initiative.id

    fresh = await client.post(
        a.g(path), headers={**a.headers, "Cache-Control": "no-cache"}
    )
    assert fresh.status_code == 200, fresh.text
    assert len(sent) == 2
    assert len(emitted(capfd, AuditEventType.AI_REQUEST_SENT)) == 1


async def test_a_summary_of_changes_records_the_document_and_needs_its_editor(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch, capfd
):
    """It sends what changed between the two versions and who saved them, and
    records the document. A member who can only read it gets no summary."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    document = await create_file(
        session, a.initiative, a.user, content=lexical_body("first")
    )
    await create_resource_grant(session, document, user=reader.user)
    for words in ("second", "third"):
        written = await client.patch(
            a.g(f"/files/{document.id}"),
            headers=a.headers,
            json={"content": lexical_body(words)},
        )
        assert written.status_code == 200, written.text
        await post_commit.settle_all()
    history = await client.get(a.g(f"/history/file/{document.id}"), headers=a.headers)
    since = [r for r in history.json()["items"] if r["action"] == "edited"][-1]["id"]
    _wire_ai(monkeypatch)
    sent: list = []

    async def stream_text(target, job, prompt, *, guild_id):
        sent.append(prompt)
        yield "Second became third."

    monkeypatch.setattr(ai_provider, "stream_text", stream_text)
    capfd.readouterr()
    path = f"/history/file/{document.id}/ai/summary"

    response = await client.post(a.g(path), headers=a.headers, json={"since": since})
    assert response.status_code == 200, response.text
    assert response.text == '{"text":"Second became third."}\n'
    (prompt,) = sent
    assert "-second\n+third" in prompt.ask and "first" not in prompt.ask
    assert f"<editors>{handle_of(a.user)}</editors>" in prompt.ask
    (row,) = emitted(capfd, AuditEventType.AI_REQUEST_SENT)
    assert row["target"] == {"type": "file", "id": document.id}
    assert row["detail"]["purpose"] == "change_summary"
    assert row["detail"]["initiative_id"] == a.initiative.id

    refused = await client.post(
        reader.g(path), headers=reader.headers, json={"since": since}
    )
    assert refused.status_code == 403, refused.text
    assert len(sent) == 1


async def test_writing_help_records_its_purpose_and_no_target(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch, capfd
):
    """It sends only text the member sent, so it names nothing in the
    community; a selection too long to send is refused unrecorded."""
    a = await acting_user(guild_role=CommunityRole.member)
    _wire_ai(monkeypatch)

    async def stream_text(*args, **kwargs):
        yield "Shorter."

    monkeypatch.setattr(ai_provider, "stream_text", stream_text)
    capfd.readouterr()

    response = await client.post(
        a.g("/ai/write"),
        headers=a.headers,
        json={"action": "shorten", "text": "The rota is sorted for March."},
    )
    assert response.status_code == 200, response.text
    assert response.text == '{"text":"Shorter."}\n'
    (row,) = emitted(capfd, AuditEventType.AI_REQUEST_SENT)
    assert row["detail"]["purpose"] == "writing"
    assert row["target"] is None

    too_long = await client.post(
        a.g("/ai/write"),
        headers=a.headers,
        json={"action": "fix", "text": "x" * 7000},
    )
    assert too_long.status_code == 400
    assert too_long.json()["detail"] == AIMessages.SELECTION_TOO_LONG
    assert emitted(capfd, AuditEventType.AI_REQUEST_SENT) == []


async def test_a_query_is_written_from_shapes_and_asked_again_when_refused(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch, capfd
):
    """It sends the datasets and the widget's shape and names nothing in the
    community. A statement the query surface refuses goes back with its
    refusal, and the one written next comes back."""
    a = await acting_user(guild_role=CommunityRole.member)
    _wire_ai(monkeypatch)
    prompts: list = []
    answers = iter(
        ["SELECT nonsense FROM tasks", "SELECT count(*) AS total FROM tasks"]
    )

    async def complete_json(target, job, prompt, answer, *, guild_id):
        prompts.append(prompt)
        return answer(sql=next(answers))

    monkeypatch.setattr(ai_provider, "complete_json", complete_json)
    capfd.readouterr()

    response = await client.post(
        a.g("/ai/query"),
        headers=a.headers,
        json={"request": "How many tasks are there?", "widget_type": "stat"},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"sql": "SELECT count(*) AS total FROM tasks"}
    first, second = prompts
    # The rules and the community's datasets come first and stay the same
    # across attempts; the widget's shape and the request follow them.
    assert (second.system, second.shared) == (first.system, first.shared)
    assert "tasks: priority enum (low|medium|high|urgent)" in first.shared
    assert "draws these columns, in this order: value, number;" in first.ask
    assert "<refused>" not in first.ask
    assert "<refused>QUERY_UNKNOWN_FIELD: nonsense</refused>" in second.ask
    (row,) = emitted(capfd, AuditEventType.AI_REQUEST_SENT)
    assert row["detail"]["purpose"] == "query"
    assert row["target"] is None


async def test_a_deployment_with_no_ai_sends_nothing_and_records_nothing(
    client: AsyncClient, session: AsyncSession, acting_user, capfd
):
    """Nothing left the deployment, so there is no disclosure to write down."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    task = await create_task(session, a.project)
    capfd.readouterr()

    response = await client.post(
        a.g(f"/tasks/{task.id}/ai/checklist"), headers=a.headers
    )
    assert response.status_code == 400
    assert response.json()["detail"] == AIMessages.NOT_ENABLED

    assert emitted(capfd, AuditEventType.AI_REQUEST_SENT) == []
