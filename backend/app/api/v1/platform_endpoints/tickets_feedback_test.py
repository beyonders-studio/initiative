"""Feedback: where it goes, what the sheet offers, what a filing becomes with
and without leave to contact its sender, and the app context that travels with
it."""

from __future__ import annotations

import json

import pytest
from sqlmodel import select

from app.api.v1.platform_endpoints import tickets_test
from app.core import cloud as cloud_module
from app.core.config import settings
from app.core.intake import IntakeStream
from app.core.messages import FeedbackMessages
from app.db.request_context import SystemGuild, Unattributed
from app.db.session import set_rls_context
from app.models.tenant.comment import Comment, CommentAudience
from app.models.tenant.intake import IntakeBinding, IntakeCase
from app.models.tenant.task import Task

TICKETS = "/api/v1/me/tickets"

operations = tickets_test.operations


@pytest.fixture
def cloud(monkeypatch):
    """This server is Initiative Cloud, the one feedback lands on."""
    monkeypatch.setattr(settings, "APP_URL", cloud_module._cloud_origin())


@pytest.fixture
async def feedback_board(session, operations):
    """The operations community, with feedback bound too."""
    await set_rls_context(session, SystemGuild(operations["guild"].id))
    session.add(
        IntakeBinding(stream=IntakeStream.feedback, project_id=operations["project"].id)
    )
    await session.commit()
    await set_rls_context(session, Unattributed())
    return operations


@pytest.fixture
async def feedback_desk(cloud, feedback_board):
    """Initiative Cloud, taking feedback."""
    return feedback_board


async def _send(client, actor, **body):
    payload = {"stream": "feedback", "type": "idea", "body": "Dark mode for print."}
    payload.update(body)
    return await client.post(
        TICKETS, data={"payload": json.dumps(payload)}, headers=actor.headers
    )


async def test_feedback_goes_to_cloud_from_any_other_server(
    client, session, acting_user, feedback_board
):
    """Feedback is about the product, so a server that isn't Initiative Cloud
    sends its people there: no form and no address of its own, and nothing
    filed on a Feedback board it set up before."""
    sender = await acting_user()
    offered = (await tickets_test._offered(client, sender))["feedback"]
    assert (offered["mode"], offered["contact"]) == ("cloud", None)

    sent = await _send(client, sender)
    assert sent.status_code == 503
    assert sent.json()["detail"] == FeedbackMessages.NOWHERE_TO_SEND
    await set_rls_context(session, SystemGuild(feedback_board["guild"].id))
    assert (await session.exec(select(IntakeCase))).all() == []


async def test_feedback_where_it_is_taken(client, session, acting_user, feedback_desk):
    """The form is offered wherever feedback is taken, of three kinds, with
    pictures and no more of them than the stream allows. The board names a
    case by its kind and how it begins. A sender who may be contacted is the
    case's filer, and their words open the conversation with them; any other
    sender's words are the description, with nobody to write to. The app
    context goes to the team where it was sent, holds only names and route
    templates, and is not sent once removed. The deployment's switch takes it
    all away."""
    sender = await acting_user()
    offered = (await tickets_test._offered(client, sender))["feedback"]
    assert offered["mode"] == "form"
    assert offered["types"] == ["idea", "problem", "praise"]

    refused = {
        "kind other": await _send(client, sender, type="other"),
        "kind rating": await _send(client, sender, type="rating"),
        "linked route": await _send(
            client, sender, context={"route": "/c/12/i/[link](https://example.org)"}
        ),
        "quoted theme": await _send(client, sender, context={"theme": "dark`"}),
        "broken locale": await _send(
            client, sender, context={"locale": "en\n- injected"}
        ),
        "files": await client.post(
            TICKETS,
            data={
                "payload": json.dumps(
                    {"stream": "feedback", "type": "idea", "body": "x"}
                )
            },
            files=[("files", (f"{n}.txt", b"words", "text/plain")) for n in range(4)],
            headers=sender.headers,
        ),
    }
    want = {name: 422 for name in refused} | {"files": 400}
    got = {name: response.status_code for name, response in refused.items()}
    assert got == want, {name: response.text for name, response in refused.items()}

    words = "Export drops the last row.\nEvery time."
    for sent in (
        await _send(client, sender, type="problem", body=words),
        await _send(client, sender, body="Print view.", contactable=True),
        await _send(client, sender, context=tickets_test.DEVICE),
        await _send(client, sender),
    ):
        assert sent.status_code == 202, sent.text

    await set_rls_context(session, SystemGuild(feedback_desk["guild"].id))
    quiet_case, contact_case, with_context, without_context = (
        await session.exec(select(IntakeCase).order_by(IntakeCase.id))
    ).all()
    tasks = {task.id: task for task in await session.exec(select(Task))}
    comments = (await session.exec(select(Comment))).all()
    await set_rls_context(session, Unattributed())

    assert quiet_case.filer_user_id is None and quiet_case.topic == "problem"
    quiet_task = tasks[quiet_case.task_id]
    assert quiet_task.title == "Problem: Export drops the last row."
    assert "did not offer to be contacted" in quiet_task.description
    assert words in quiet_task.description

    assert contact_case.filer_user_id == sender.user.id
    assert contact_case.filer_subject is None and contact_case.topic == "idea"
    assert tasks[contact_case.task_id].title == "Idea: Print view."
    (opening,) = comments
    assert (opening.subject_type, opening.subject_id) == ("task", contact_case.task_id)
    assert opening.audience == CommentAudience.filer
    assert opening.content == "Print view."

    for value in tickets_test.DEVICE.values():
        assert f"`{value}`" in tasks[with_context.task_id].description
    assert "Where the app was" not in tasks[without_context.task_id].description

    owner = await acting_user()
    turned = await client.put(
        "/api/v1/settings/intake/feedback-enabled",
        json={"enabled": False},
        headers=owner.headers,
    )
    assert turned.status_code == 200
    assert turned.json()["feedback_enabled"] is False
    offered = (await tickets_test._offered(client, sender))["feedback"]
    assert (offered["mode"], offered["contact"]) == ("none", None)
    sent = await _send(client, sender)
    assert sent.status_code == 503
    assert sent.json()["detail"] == FeedbackMessages.NOWHERE_TO_SEND
