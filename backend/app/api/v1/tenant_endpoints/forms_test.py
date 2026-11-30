"""The forms tool: building a form in a draft, publishing numbered versions,
and the responses to them.

Covers building and publishing; a published version never changing; drafts
read by the form's writers alone; filling a form in, with required questions
and sections shown on an answer; one response from each person; who reads a
response (its respondent and the form's writers, in lists, by id, and through
search); who changes one, the lock once submitted, and sending one back;
asking people again; the summary; community forms, which the community forms
plug-in holds; an initiative's join form and who answers its join requests;
the community's entry form; a form an event's going waits on; and forms and
responses as blockers.
"""

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from httpx2 import AsyncClient
from sqlalchemy.exc import DBAPIError
from sqlmodel import delete, select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import FormMessages, KindMessages
from app.core.relationships import RelationshipType
from app.core.tools import Tool
from app.models.platform.guild import CommunityRole, GuildMembership
from app.models.tenant.form import Form
from app.models.tenant.guild_setting import GuildSetting
from app.models.tenant.initiative import Initiative
from app.models.tenant.metadata import MetadataType
from app.models.tenant.resource_grant import ResourceGrant
from app.services.tenant import entry_forms
from app.services.tenant import initiatives as initiatives_service
from app.testing import (
    create_calendar,
    create_calendar_event,
    create_form,
    create_form_response,
    create_form_version,
    create_guild_plugin,
    create_project,
    create_relationship,
    create_resource_grant,
    create_tag,
    create_task,
    grant_role_permission,
    route_session_to_guild,
)

_CHOICES = [
    {"value": "yes", "label": "Yes"},
    {"value": "no", "label": "No"},
]


def _question(key: str, name: str, type_: str = "text", **extra) -> dict:
    definition = {"name": name, "type": type_}
    if "options" in extra:
        definition["options"] = extra.pop("options")
    return {"key": key, "definition": definition, **extra}


async def _team(session: AsyncSession, acting_user):
    """A form's writer and two members who may fill it in."""
    writer = await acting_user(guild_role=CommunityRole.member, initiative=True)
    members = [
        await acting_user(
            guild_role=CommunityRole.member,
            guild=writer.guild,
            initiative=writer.initiative,
            initiative_role="member",
        )
        for _ in range(2)
    ]
    await grant_role_permission(session, writer.initiative, Tool.form.view_permission)
    return writer, *members


async def test_a_form_is_built_in_its_draft_and_published_as_numbered_versions(
    client: AsyncClient, acting_user
):
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    made = await client.post(
        a.g("/forms/"),
        headers=a.headers,
        json={"name": "Venue request", "initiative_id": a.initiative.id},
    )
    assert made.status_code == 201, made.text
    form = made.json()
    assert form["current_version_id"] is None
    assert form["draft_version_id"] is not None
    form_id = form["id"]

    nothing = await client.post(
        a.g(f"/forms/{form_id}/publish"), headers=a.headers, json={}
    )
    assert nothing.status_code == 422
    assert nothing.json()["detail"] == FormMessages.EMPTY_DRAFT

    saved = await client.put(
        a.g(f"/forms/{form_id}/draft"),
        headers=a.headers,
        json={
            "sections": [
                {
                    "key": "s1",
                    "title": "The event",
                    "questions": [
                        _question("when", "When is it?", "date", required=True),
                        _question("catering", "Catering?", "select", options=_CHOICES),
                    ],
                },
                {
                    "key": "s2",
                    "show_when": {"question": "catering", "options": ["yes"]},
                    "questions": [_question("guests", "How many guests?", "number")],
                },
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    draft = saved.json()
    assert draft["version_number"] is None
    assert [q["key"] for s in draft["sections"] for q in s["questions"]] == [
        "when",
        "catering",
        "guests",
    ]
    asked = draft["sections"][0]["questions"][0]["definition"]
    assert (asked["name"], asked["type"]) == ("When is it?", "date")

    published = await client.post(
        a.g(f"/forms/{form_id}/publish"), headers=a.headers, json={}
    )
    assert published.status_code == 200, published.text
    assert published.json()["version_number"] == 1
    read = (await client.get(a.g(f"/forms/{form_id}"), headers=a.headers)).json()
    assert (read["current_version_number"], read["draft_version_id"]) == (1, None)

    # The next edit starts a draft from the current version; version 1 keeps
    # its questions as they were asked.
    again = await client.put(
        a.g(f"/forms/{form_id}/draft"),
        headers=a.headers,
        json={
            "sections": [
                {"key": "s1", "questions": [_question("when", "Which day?", "date")]}
            ]
        },
    )
    assert again.status_code == 200, again.text
    assert again.json()["id"] != published.json()["id"]
    v1 = await client.get(
        a.g(f"/forms/{form_id}/versions/{published.json()['id']}"), headers=a.headers
    )
    assert v1.json()["sections"][0]["questions"][0]["definition"]["name"] == (
        "When is it?"
    )
    second = await client.post(
        a.g(f"/forms/{form_id}/publish"), headers=a.headers, json={}
    )
    assert second.json()["version_number"] == 2
    versions = await client.get(a.g(f"/forms/{form_id}/versions"), headers=a.headers)
    assert [v["version_number"] for v in versions.json()["items"]] == [2, 1]


async def test_a_published_version_never_changes(
    session: AsyncSession, acting_user, reading_as
):
    """The database refuses its own writer a change to a published version,
    or to a question it owns, and deleting either; the draft is theirs to
    change."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    form = await create_form(session, a.initiative, a.user)
    version = await create_form_version(session, form, a.user)
    draft = await create_form_version(session, form, a.user, published=False)
    writer = await reading_as(a.user.id, a.guild.id)
    for statement in (
        f"UPDATE form_versions SET questions = '[]' WHERE id = {version.id}",
        (
            "UPDATE metadata_definitions SET name = 'Changed'"
            f" WHERE form_version_id = {version.id}"
        ),
    ):
        with pytest.raises(DBAPIError, match="a published version"):
            await writer.exec(sa.text(statement))
        await writer.rollback()
    for statement in (
        f"DELETE FROM form_versions WHERE id = {version.id}",
        f"DELETE FROM metadata_definitions WHERE form_version_id = {version.id}",
    ):
        assert (await writer.exec(sa.text(statement))).rowcount == 0
    changed = await writer.exec(
        sa.text(
            "UPDATE metadata_definitions SET name = 'Changed'"
            f" WHERE form_version_id = {draft.id}"
        )
    )
    assert changed.rowcount == 1


async def test_a_draft_is_read_by_the_forms_writers_alone(
    client: AsyncClient, session: AsyncSession, acting_user
):
    writer, member, _ = await _team(session, acting_user)
    form = await create_form(session, writer.initiative, writer.user)
    await create_form_version(session, form, writer.user)
    draft = await create_form_version(session, form, writer.user, published=False)

    as_member = await client.get(writer.g(f"/forms/{form.id}"), headers=member.headers)
    assert as_member.status_code == 200, as_member.text
    assert as_member.json()["draft_version_id"] is None
    assert (
        await client.get(
            writer.g(f"/forms/{form.id}/versions/{draft.id}"), headers=member.headers
        )
    ).status_code == 404
    listed = await client.get(
        writer.g(f"/forms/{form.id}/versions"), headers=member.headers
    )
    assert [v["version_number"] for v in listed.json()["items"]] == [1]
    as_writer = await client.get(writer.g(f"/forms/{form.id}"), headers=writer.headers)
    assert as_writer.json()["draft_version_id"] == draft.id


async def test_filling_a_form_in_checks_the_required_questions_it_shows(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A draft saves what is filled in; Submit is refused while a required
    question of a section the answers show is empty. A hidden section's
    required question is not required."""
    writer, member, _ = await _team(session, acting_user)
    form = await create_form(session, writer.initiative, writer.user)
    version = await create_form_version(
        session,
        form,
        writer.user,
        questions=[
            {"name": "Name", "type": MetadataType.text, "required": True},
            {"name": "Catering?", "type": MetadataType.select, "options": _CHOICES},
            {"name": "Guests", "type": MetadataType.number, "required": True},
        ],
        show_when={"question": "q2", "options": ["yes"]},
    )
    name, catering, guests = (
        q["property_id"] for s in version.questions for q in s["questions"]
    )
    url = writer.g(f"/forms/{form.id}/responses")

    refused = await client.post(
        url, headers=member.headers, json={"submit": True, "answers": []}
    )
    assert refused.status_code == 422
    assert refused.json()["detail"] == FormMessages.REQUIRED_UNANSWERED

    draft = await client.post(
        url,
        headers=member.headers,
        json={"answers": [{"property_id": catering, "value": "yes"}]},
    )
    assert draft.status_code == 201, draft.text
    response_id = draft.json()["id"]
    assert draft.json()["submitted_at"] is None
    one = member.g(f"/form-responses/{response_id}")

    shown = await client.patch(
        one,
        headers=member.headers,
        json={"answers": [{"property_id": name, "value": "Ada"}], "submit": True},
    )
    assert shown.status_code == 422
    assert shown.json()["detail"] == FormMessages.REQUIRED_UNANSWERED
    # An answer in a section the answers then hide is taken away at submit.
    assert (
        await client.patch(
            one,
            headers=member.headers,
            json={"answers": [{"property_id": guests, "value": 3}]},
        )
    ).status_code == 200

    # The refused submit wrote nothing, its answer included.
    hidden = await client.patch(
        one,
        headers=member.headers,
        json={
            "answers": [
                {"property_id": name, "value": "Ada"},
                {"property_id": catering, "value": "no"},
            ],
            "submit": True,
        },
    )
    assert hidden.status_code == 200, hidden.text
    body = hidden.json()
    assert body["submitted_at"] is not None
    assert {a["property_id"]: a["value"] for a in body["answers"]} == {
        name: "Ada",
        catering: "no",
    }
    # Answers are not the initiative's properties.
    assert body["properties"] == []
    assert guests not in {a["property_id"] for a in body["properties"]}


async def test_one_response_from_each_person_unless_the_form_takes_more(
    client: AsyncClient, session: AsyncSession, acting_user
):
    writer, member, _ = await _team(session, acting_user)
    form = await create_form(session, writer.initiative, writer.user)
    await create_form_version(session, form, writer.user)
    url = writer.g(f"/forms/{form.id}/responses")

    assert (await client.post(url, headers=member.headers, json={})).status_code == 201
    second = await client.post(url, headers=member.headers, json={})
    assert second.status_code == 409
    assert second.json()["detail"] == FormMessages.ALREADY_ANSWERED

    await client.patch(
        writer.g(f"/forms/{form.id}"),
        headers=writer.headers,
        json={"one_per_person": False},
    )
    assert (await client.post(url, headers=member.headers, json={})).status_code == 201


async def test_a_response_is_read_by_its_respondent_and_the_forms_writers(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Another member who fills the same form in reads only their own: in the
    list, by id, in the form's count and through search."""
    writer, first, second = await _team(session, acting_user)
    form = await create_form(session, writer.initiative, writer.user, name="Intake")
    await create_form_version(session, form, writer.user)
    theirs = await create_form_response(session, form, first.user)
    mine = await create_form_response(session, form, second.user)
    url = writer.g(f"/forms/{form.id}/responses")

    listed = await client.get(url, headers=second.headers)
    assert [r["id"] for r in listed.json()["items"]] == [mine.id]
    assert (
        await client.get(
            writer.g(f"/form-responses/{theirs.id}"), headers=second.headers
        )
    ).status_code == 404
    read = await client.get(writer.g(f"/forms/{form.id}"), headers=second.headers)
    assert read.json()["response_count"] == 1
    assert read.json()["my_response"]["id"] == mine.id

    everyone = await client.get(url, headers=writer.headers)
    assert {r["id"] for r in everyone.json()["items"]} == {theirs.id, mine.id}

    async def found(actor, name: str = "Intake") -> set[int]:
        searched = await client.get(
            writer.g("/search/"),
            headers=actor.headers,
            params={"search": name, "types": "form_response"},
        )
        assert searched.status_code == 200, searched.text
        return {
            h["entity_id"]
            for h in searched.json()["items"]
            if h["entity_type"] == "form_response"
        }

    assert await found(writer) == {theirs.id, mine.id}
    assert await found(second) == {mine.id}
    # Found by the form's name as it is now.
    renamed = await client.patch(
        writer.g(f"/forms/{form.id}"), headers=writer.headers, json={"name": "Requests"}
    )
    assert renamed.status_code == 200, renamed.text
    assert await found(writer, "Requests") == {theirs.id, mine.id}


async def test_only_the_respondent_changes_a_response_and_a_writer_sends_it_back(
    client: AsyncClient, session: AsyncSession, acting_user, reading_as
):
    writer, member, _ = await _team(session, acting_user)
    form = await create_form(session, writer.initiative, writer.user)
    version = await create_form_version(
        session,
        form,
        writer.user,
        questions=[{"name": "Name", "type": MetadataType.text, "required": True}],
    )
    (question,) = (q["property_id"] for s in version.questions for q in s["questions"])
    response = await create_form_response(
        session, form, member.user, answers={question: "Mine"}
    )
    one = writer.g(f"/form-responses/{response.id}")

    changed = await client.patch(
        one,
        headers=writer.headers,
        json={"answers": [{"property_id": question, "value": "Theirs"}]},
    )
    assert changed.status_code == 403
    assert changed.json()["detail"] == FormMessages.RESPONDENT_ONLY

    not_theirs = await client.post(f"{one}/reopen", headers=member.headers)
    assert not_theirs.status_code == 403
    reopened = await client.post(f"{one}/reopen", headers=writer.headers)
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["submitted_at"] is None
    again = await client.post(f"{one}/reopen", headers=writer.headers)
    assert again.json()["detail"] == FormMessages.NOT_SUBMITTED

    edited = await client.patch(
        one,
        headers=member.headers,
        json={"answers": [{"property_id": question, "value": "Fixed"}], "submit": True},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["answers"][0]["value"] == "Fixed"

    # Submitted, it is locked: the form doesn't let people edit after
    # submitting.
    locked = await client.patch(
        one,
        headers=member.headers,
        json={"answers": [{"property_id": question, "value": "Again"}]},
    )
    assert locked.status_code == 409
    assert locked.json()["detail"] == FormMessages.SUBMITTED

    # The database holds both to it: the writer writes no answer, and the
    # respondent neither changes one nor sends it back themselves.
    change = sa.text(
        "UPDATE metadata_values SET value_text = 'Theirs'"
        f" WHERE entity_type = 'form_response' AND entity_id = {response.id}"
    )
    as_writer = await reading_as(writer.user.id, writer.guild.id)
    assert (await as_writer.exec(change)).rowcount == 0
    await as_writer.rollback()
    as_member = await reading_as(member.user.id, writer.guild.id)
    assert (await as_member.exec(change)).rowcount == 0
    await as_member.rollback()
    with pytest.raises(DBAPIError, match="only a writer sends"):
        await as_member.exec(
            sa.text(
                f"UPDATE form_responses SET submitted_at = NULL WHERE id = {response.id}"
            )
        )
    await as_member.rollback()

    await client.patch(
        writer.g(f"/forms/{form.id}"),
        headers=writer.headers,
        json={"edit_after_submit": True},
    )
    assert (
        await client.patch(
            one,
            headers=member.headers,
            json={"answers": [{"property_id": question, "value": "Again"}]},
        )
    ).status_code == 200
    # Edited after submitting, it stays complete.
    emptied = await client.patch(
        one, headers=member.headers, json={"removed": [question]}
    )
    assert emptied.json()["detail"] == FormMessages.REQUIRED_UNANSWERED


async def test_asking_again_makes_earlier_responses_stop_counting(
    client: AsyncClient, session: AsyncSession, acting_user
):
    writer, member, _ = await _team(session, acting_user)
    form = await create_form(session, writer.initiative, writer.user)
    await create_form_version(session, form, writer.user)
    earlier = await create_form_response(session, form, member.user)
    publish = writer.g(f"/forms/{form.id}/publish")
    read = writer.g(f"/forms/{form.id}")
    # Published without asking again, the answer to version 1 is still theirs.
    await create_form_version(session, form, writer.user, published=False)
    kept = await client.post(publish, headers=writer.headers, json={"ask_again": False})
    assert kept.status_code == 200, kept.text
    mine = (await client.get(read, headers=member.headers)).json()["my_response"]
    assert mine["id"] == earlier.id
    await create_form_version(session, form, writer.user, published=False)

    published = await client.post(
        publish, headers=writer.headers, json={"ask_again": True}
    )
    assert published.status_code == 200, published.text
    asked = (await client.get(read, headers=member.headers)).json()
    assert (asked["counts_from_version"], asked["my_response"]) == (3, None)
    old = await client.get(
        writer.g(f"/form-responses/{earlier.id}"), headers=member.headers
    )
    assert (old.json()["version_number"], old.json()["counts"]) == (1, False)
    assert (
        await client.post(
            writer.g(f"/forms/{form.id}/responses"), headers=member.headers, json={}
        )
    ).status_code == 201


async def test_the_summary_counts_answers_per_option(
    client: AsyncClient, session: AsyncSession, acting_user
):
    writer, first, second = await _team(session, acting_user)
    form = await create_form(session, writer.initiative, writer.user)
    version = await create_form_version(
        session,
        form,
        writer.user,
        questions=[
            {"name": "Catering?", "type": MetadataType.select, "options": _CHOICES},
            {"name": "Notes", "type": MetadataType.text},
        ],
    )
    choice, notes = (
        q["property_id"] for s in version.questions for q in s["questions"]
    )
    await create_form_response(
        session, form, first.user, answers={choice: "yes", notes: "Vegan"}
    )
    await create_form_response(session, form, second.user, answers={choice: "yes"})

    assert (
        await client.get(writer.g(f"/forms/{form.id}/summary"), headers=first.headers)
    ).status_code == 403
    summary = await client.get(
        writer.g(f"/forms/{form.id}/summary"), headers=writer.headers
    )
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["responses"] == 2
    by_key = {q["key"]: q for q in body["questions"]}
    assert by_key["q1"]["answered"] == 2
    assert by_key["q1"]["options"] == [{"value": "yes", "count": 2}]
    assert (by_key["q2"]["answered"], by_key["q2"]["options"]) == (1, None)


async def test_the_communitys_forms_are_its_surface_holders_to_make(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A community form needs the surface and the plug-in, whose install owns
    it. Any member fills it in, and reads only their own response; whoever is
    given write on it reads them all."""
    admin = await acting_user(guild_role=CommunityRole.admin)
    member = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)

    no_plugin = await client.post(
        admin.g("/forms/"), headers=admin.headers, json={"name": "IT request"}
    )
    assert no_plugin.status_code == 403
    assert no_plugin.json()["detail"] == KindMessages.COMMUNITY_PLUGIN_REQUIRED

    await create_guild_plugin(
        session,
        admin.guild,
        admin.user,
        definition={"plugin_kind": "tool_instance", "tool": Tool.form.value},
        name="Community forms",
        plugin_kind="tool_instance",
    )
    not_theirs = await client.post(
        member.g("/forms/"), headers=member.headers, json={"name": "IT request"}
    )
    assert not_theirs.status_code == 403

    made = await client.post(
        admin.g("/forms/"), headers=admin.headers, json={"name": "IT request"}
    )
    assert made.status_code == 201, made.text
    form_id = made.json()["id"]
    assert made.json()["initiative_id"] is None
    await client.put(
        admin.g(f"/forms/{form_id}/draft"),
        headers=admin.headers,
        json={"sections": [{"key": "s1", "questions": [_question("what", "What?")]}]},
    )
    await client.post(
        admin.g(f"/forms/{form_id}/publish"), headers=admin.headers, json={}
    )

    answered = await client.post(
        member.g(f"/forms/{form_id}/responses"), headers=member.headers, json={}
    )
    assert answered.status_code == 201, answered.text
    listed = await client.get(
        admin.g(f"/forms/{form_id}/responses"), headers=admin.headers
    )
    assert [r["id"] for r in listed.json()["items"]] == [answered.json()["id"]]
    community = await client.get(
        member.g("/forms/"), headers=member.headers, params={"scope": "community"}
    )
    assert [f["id"] for f in community.json()["items"]] == [form_id]


async def test_a_response_about_an_item_reads_to_whoever_reads_the_item(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A response filled in about a task reads to whoever reads the task, as
    well as to its respondent and the form's writers; one about nothing does
    not. A response may only be about something its respondent can read."""
    writer, first, second = await _team(session, acting_user)
    project = await create_project(session, writer.initiative, writer.user)
    await create_resource_grant(session, project, all_initiative_members=True)
    task = await create_task(session, project)
    other = await create_task(session, project)
    hidden = await create_task(
        session, await create_project(session, writer.initiative, writer.user)
    )
    form = await create_form(session, writer.initiative, writer.user)
    await create_form_version(session, form, writer.user)
    about = await create_form_response(
        session, form, first.user, subject_kind="task", subject_id=task.id
    )
    await create_form_response(session, form, writer.user)
    url = writer.g(f"/forms/{form.id}/responses")

    listed = await client.get(url, headers=second.headers)
    assert [r["id"] for r in listed.json()["items"]] == [about.id]
    for task_id, expected in ((task.id, [about.id]), (other.id, [])):
        about_task = await client.get(
            url,
            headers=writer.headers,
            params={"subject_kind": "task", "subject_id": task_id},
        )
        assert [r["id"] for r in about_task.json()["items"]] == expected

    answered = await client.post(
        url,
        headers=second.headers,
        json={"subject": {"kind": "task", "id": other.id}},
    )
    assert answered.status_code == 201, answered.text
    assert answered.json()["subject"] == {"kind": "task", "id": other.id}
    refused = await client.post(
        url,
        headers=second.headers,
        json={"subject": {"kind": "task", "id": hidden.id}},
    )
    assert refused.status_code == 422
    assert refused.json()["detail"] == FormMessages.SUBJECT_INVALID


async def _community_form(session: AsyncSession, initiative, maker, **overrides):
    """A community form every member reads, with one published version.
    ``initiative`` only routes the session into its community."""
    form = await create_form(
        session, initiative, maker, initiative_id=None, **overrides
    )
    await create_form_version(session, form, maker)
    return form


async def test_an_initiative_asks_its_join_form_before_anyone_joins(
    client: AsyncClient, session: AsyncSession, acting_user, reading_as
):
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    joiner = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    form = await _community_form(
        session, admin.initiative, admin.user, name="About you"
    )
    initiative = admin.initiative.id

    # One that takes no answers yet asks nothing, so it is never set.
    unpublished = await create_form(
        session, admin.initiative, admin.user, initiative_id=None
    )
    nothing_to_answer = await client.patch(
        admin.g(f"/initiatives/{initiative}"),
        headers=admin.headers,
        json={"join_policy": "open", "join_form_id": unpublished.id},
    )
    assert nothing_to_answer.json()["detail"] == FormMessages.ASKED_FORM_INVALID

    with_auto_join = await client.patch(
        admin.g(f"/initiatives/{initiative}"),
        headers=admin.headers,
        json={"join_policy": "open", "auto_join": True, "join_form_id": form.id},
    )
    assert with_auto_join.status_code == 400
    assert with_auto_join.json()["detail"] == FormMessages.AUTO_JOIN_WITH_FORM
    set_form = await client.patch(
        admin.g(f"/initiatives/{initiative}"),
        headers=admin.headers,
        json={"join_policy": "open", "join_form_id": form.id},
    )
    assert set_form.status_code == 200, set_form.text
    assert set_form.json()["join_form_id"] == form.id

    refused = await client.post(
        admin.g(f"/initiatives/{initiative}/join"), headers=joiner.headers
    )
    assert refused.status_code == 409
    assert refused.json()["detail"] == FormMessages.JOIN_FORM_UNANSWERED
    assert refused.json()["params"] == {"form_id": form.id, "subject_id": initiative}
    # The database holds the membership to it too.
    joining = await reading_as(joiner.user.id, admin.guild.id)
    row = (
        await joining.exec(select(Initiative).where(Initiative.id == initiative))
    ).one()
    with pytest.raises(DBAPIError, match="row-level security"):
        await initiatives_service.self_join(
            joining, initiative=row, user_id=joiner.user.id
        )
    await joining.rollback()

    answered = await client.post(
        admin.g(f"/forms/{form.id}/responses"),
        headers=joiner.headers,
        json={"submit": True, "subject": {"kind": "initiative", "id": initiative}},
    )
    assert answered.status_code == 201, answered.text
    # Answered once per person from then on, an answer about anything counts.
    per_person = await client.patch(
        admin.g(f"/forms/{form.id}"),
        headers=admin.headers,
        json={"answers_per": "person"},
    )
    assert per_person.json()["answers_per"] == "person", per_person.text
    joined = await client.post(
        admin.g(f"/initiatives/{initiative}/join"), headers=joiner.headers
    )
    assert joined.status_code == 200, joined.text


async def test_a_role_given_join_requests_answers_them_and_reads_their_answers(
    client: AsyncClient, session: AsyncSession, acting_user, reading_as
):
    """The join request carries its answer; whoever answers the queue reads
    it, a role given the permission among them, and nobody else does."""
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    reviewer = await acting_user(
        guild_role=CommunityRole.member,
        guild=manager.guild,
        initiative=manager.initiative,
        initiative_role="member",
    )
    knocker = await acting_user(guild_role=CommunityRole.member, guild=manager.guild)
    admin = await acting_user(guild_role=CommunityRole.admin, guild=manager.guild)
    form = await _community_form(session, manager.initiative, admin.user)
    initiative = manager.initiative.id
    await client.patch(
        manager.g(f"/initiatives/{initiative}"),
        headers=manager.headers,
        json={"join_policy": "request", "join_form_id": form.id},
    )
    requests = manager.g(f"/initiatives/{initiative}/join-requests")

    unanswered = await client.post(requests, headers=knocker.headers, json={})
    assert unanswered.json()["detail"] == FormMessages.JOIN_FORM_UNANSWERED
    response = await client.post(
        manager.g(f"/forms/{form.id}/responses"),
        headers=knocker.headers,
        json={"submit": True, "subject": {"kind": "initiative", "id": initiative}},
    )
    response_id = response.json()["id"]
    asked = await client.post(requests, headers=knocker.headers, json={})
    assert asked.status_code == 201, asked.text
    assert asked.json()["response"]["id"] == response_id
    assert asked.json()["response"]["form_id"] == form.id
    # The request keeps who asked and the answer they asked with.
    elsewhere = await create_form_response(session, form, admin.user)
    handler = await reading_as(manager.user.id, manager.guild.id)
    for change in (f"response_id = {elsewhere.id}", f"user_id = {admin.user.id}"):
        with pytest.raises(DBAPIError, match="keeps who asked"):
            await handler.exec(
                sa.text(
                    f"UPDATE initiative_join_requests SET {change}"
                    f" WHERE id = {asked.json()['id']}"
                )
            )
        await handler.rollback()
    answer = manager.g(f"/form-responses/{response_id}")

    assert (await client.get(requests, headers=reviewer.headers)).status_code == 403
    assert (await client.get(answer, headers=reviewer.headers)).status_code == 404
    assert (await client.get(answer, headers=manager.headers)).status_code == 200

    initiative_url = manager.g(f"/initiatives/{initiative}")
    read = await client.get(initiative_url, headers=reviewer.headers)
    assert read.json()["can"]["answer_join_requests"] is False
    await grant_role_permission(session, manager.initiative, "join_requests_resolve")
    read = await client.get(initiative_url, headers=reviewer.headers)
    assert read.json()["can"]["answer_join_requests"] is True
    queue = await client.get(requests, headers=reviewer.headers)
    assert [r["response"]["id"] for r in queue.json()] == [response_id]
    assert (await client.get(answer, headers=reviewer.headers)).status_code == 200
    approved = await client.post(
        f"{requests}/{asked.json()['id']}/approve", headers=reviewer.headers
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"


async def test_a_newcomer_who_leaves_the_entry_form_unanswered_is_removed(
    client: AsyncClient, session: AsyncSession, acting_user, reading_as
):
    """Only people who joined after it was set are asked; one who answered,
    in any version, stays, and the rest are removed once the window ends."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    early = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    form = await _community_form(session, admin.initiative, admin.user)
    member = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    assert (
        await client.put(
            member.g("/entry-form/"),
            headers=member.headers,
            json={"form_id": form.id},
        )
    ).status_code == 403
    # The database holds the setting to the community's administrators too.
    as_member = await reading_as(member.user.id, admin.guild.id)
    with pytest.raises(DBAPIError, match="the community decides this"):
        await as_member.exec(
            sa.text(
                f"UPDATE guild_settings SET entry_form_id = {form.id},"
                " entry_form_set_at = now()"
            )
        )
    await as_member.rollback()
    # One whose sharing leaves members out asks nobody, so it is never set.
    narrow = await _community_form(session, admin.initiative, admin.user)
    await route_session_to_guild(session, admin.guild.id)
    await session.exec(
        delete(ResourceGrant).where(
            ResourceGrant.resource_type == Tool.form,
            ResourceGrant.resource_id == narrow.id,
            ResourceGrant.all_initiative_members,
        )
    )
    await session.commit()
    refused = await client.put(
        admin.g("/entry-form/"),
        headers=admin.headers,
        json={"form_id": narrow.id, "window_hours": 1},
    )
    assert refused.json()["detail"] == FormMessages.ASKED_FORM_INVALID
    set_form = await client.put(
        admin.g("/entry-form/"),
        headers=admin.headers,
        json={"form_id": form.id, "window_hours": 1},
    )
    assert set_form.status_code == 200, set_form.text
    # Nor does a member clear it by removing the settings row.
    with pytest.raises(DBAPIError, match="the community decides this"):
        await as_member.exec(sa.text("DELETE FROM guild_settings"))
    await as_member.rollback()
    late = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    answered = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    await create_form_response(session, form, answered.user)

    owed = await client.get(late.g("/entry-form/"), headers=late.headers)
    assert owed.json()["owed"]["form_id"] == form.id
    # Archived, it takes no answers and asks nothing.
    await route_session_to_guild(session, admin.guild.id)
    archive = update(Form).where(Form.id == form.id)
    await session.exec(archive.values(archived_at=datetime.now(UTC)))
    await session.commit()
    closed = await client.get(late.g("/entry-form/"), headers=late.headers)
    assert closed.json()["owed"] is None
    await route_session_to_guild(session, admin.guild.id)
    await session.exec(archive.values(archived_at=None))
    await session.commit()
    for kept in (early, answered):
        read = await client.get(kept.g("/entry-form/"), headers=kept.headers)
        assert read.json()["owed"] is None

    # The window passes.
    now = datetime.now(UTC)
    guild_id = admin.guild.id
    await route_session_to_guild(session, guild_id)
    await session.exec(
        update(GuildSetting).values(entry_form_set_at=now - timedelta(hours=3))
    )
    for actor, hours in ((early, 4), (late, 2), (answered, 2), (member, 4)):
        await session.exec(
            update(GuildMembership)
            .where(
                GuildMembership.guild_id == guild_id,
                GuildMembership.user_id == actor.user.id,
            )
            .values(joined_at=now - timedelta(hours=hours))
        )
    await session.commit()
    await route_session_to_guild(session, guild_id)
    assert await entry_forms.bounce(session, guild_id) is None

    members = set(
        (
            await session.exec(
                select(GuildMembership.user_id).where(
                    GuildMembership.guild_id == guild_id
                )
            )
        ).all()
    )
    assert late.user.id not in members
    assert {early.user.id, answered.user.id, member.user.id} <= members


async def test_going_to_an_event_that_depends_on_a_form_takes_an_answer_first(
    client: AsyncClient, session: AsyncSession, acting_user
):
    writer, member, other = await _team(session, acting_user)
    calendar = await create_calendar(session, writer.initiative, writer.user)
    event = await create_calendar_event(session, calendar, writer.user)
    form = await create_form(session, writer.initiative, writer.user)
    await create_form_version(session, form, writer.user)
    # One with nothing to fill in yet asks nothing.
    unpublished = await create_form(session, writer.initiative, writer.user)
    for needed in (form, unpublished):
        await create_relationship(
            session,
            writer.guild,
            source=("calendar_event", event.id),
            target=("form", needed.id),
            relationship_type=RelationshipType.depends_on,
        )
    rsvp = writer.g(f"/calendar-events/{event.id}/rsvp")

    going = await client.patch(
        rsvp, headers=member.headers, json={"rsvp_status": "accepted"}
    )
    assert going.status_code == 409
    assert going.json()["detail"] == FormMessages.REQUIRED_TO_RSVP
    declined = await client.patch(
        rsvp, headers=member.headers, json={"rsvp_status": "declined"}
    )
    assert declined.status_code == 200, declined.text

    answered = await client.post(
        writer.g(f"/forms/{form.id}/responses"),
        headers=member.headers,
        json={"submit": True, "subject": {"kind": "calendar_event", "id": event.id}},
    )
    assert answered.status_code == 201, answered.text
    assert (
        await client.patch(
            rsvp, headers=member.headers, json={"rsvp_status": "accepted"}
        )
    ).status_code == 200
    # Each attendee answers about the event for themselves.
    assert (
        await client.patch(
            rsvp, headers=other.headers, json={"rsvp_status": "accepted"}
        )
    ).json()["detail"] == FormMessages.REQUIRED_TO_RSVP

    # A form one occurrence of a series needs is answered about that one.
    begins = datetime.now(UTC) + timedelta(days=1)
    week = timedelta(days=7)
    series = await create_calendar_event(
        session,
        calendar,
        writer.user,
        start_at=begins,
        end_at=begins + timedelta(hours=1),
        recurrence="RRULE:FREQ=WEEKLY",
    )
    occurrence = await create_calendar_event(
        session,
        calendar,
        writer.user,
        start_at=begins + week,
        end_at=begins + week + timedelta(hours=1),
        series_id=series.id,
        original_start=begins + week,
    )
    briefing = await create_form(session, writer.initiative, writer.user)
    await create_form_version(session, briefing, writer.user)
    await create_relationship(
        session,
        writer.guild,
        source=("calendar_event", occurrence.id),
        target=("form", briefing.id),
        relationship_type=RelationshipType.depends_on,
    )
    one = writer.g(f"/calendar-events/{occurrence.id}/rsvp")
    asked = await client.patch(
        one, headers=member.headers, json={"rsvp_status": "accepted"}
    )
    assert asked.status_code == 409, asked.text
    params = {key: int(value) for key, value in asked.json()["params"].items()}
    assert params == {"form_id": briefing.id, "subject_id": occurrence.id}
    await client.post(
        writer.g(f"/forms/{briefing.id}/responses"),
        headers=member.headers,
        json={
            "submit": True,
            "subject": {"kind": "calendar_event", "id": occurrence.id},
        },
    )
    assert (
        await client.patch(
            one, headers=member.headers, json={"rsvp_status": "accepted"}
        )
    ).status_code == 200


async def test_a_form_and_a_response_hold_work_back_until_answered(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """For each item, a form holds a task until anybody answers about it;
    once per person, until the reader has answered. A response holds work
    until it is submitted."""
    writer, first, second = await _team(session, acting_user)
    project = await create_project(session, writer.initiative, writer.user)
    await create_resource_grant(session, project, all_initiative_members=True)
    task = await create_task(session, project)
    other = await create_task(session, project)
    form = await create_form(session, writer.initiative, writer.user)
    await create_form_version(session, form, writer.user)
    for source, target in (
        (("task", task.id), ("form", form.id)),
        (("task", other.id), ("form", form.id)),
    ):
        await create_relationship(
            session,
            writer.guild,
            source=source,
            target=target,
            relationship_type=RelationshipType.depends_on,
        )

    async def blocked(actor, task_id: int) -> int:
        read = await client.get(writer.g(f"/tasks/{task_id}"), headers=actor.headers)
        assert read.status_code == 200, read.text
        return read.json()["blocked_by_open_count"]

    assert await blocked(writer, task.id) == 1
    await create_form_response(
        session, form, first.user, subject_kind="task", subject_id=task.id
    )
    assert (await blocked(writer, task.id), await blocked(writer, other.id)) == (0, 1)

    await client.patch(
        writer.g(f"/forms/{form.id}"),
        headers=writer.headers,
        json={"answers_per": "person"},
    )
    assert (await blocked(writer, other.id), await blocked(first, other.id)) == (1, 0)

    draft = await create_form_response(session, form, second.user, submitted=False)
    waiting = await create_task(session, project)
    await create_relationship(
        session,
        writer.guild,
        source=("task", waiting.id),
        target=("form_response", draft.id),
        relationship_type=RelationshipType.depends_on,
    )
    assert await blocked(second, waiting.id) == 1
    submitted = await client.patch(
        writer.g(f"/form-responses/{draft.id}"),
        headers=second.headers,
        json={"submit": True},
    )
    assert submitted.status_code == 200, submitted.text
    assert await blocked(second, waiting.id) == 0


async def test_writers_tag_responses_and_each_person_lists_their_own(
    client: AsyncClient, session: AsyncSession, acting_user
):
    writer, member, _ = await _team(session, acting_user)
    form = await create_form(session, writer.initiative, writer.user)
    await create_form_version(session, form, writer.user)
    await client.patch(
        writer.g(f"/forms/{form.id}"),
        headers=writer.headers,
        json={"one_per_person": False, "description": None},
    )
    theirs = await create_form_response(session, form, member.user)
    await create_form_response(session, form, writer.user)
    tag = await create_tag(session, writer.guild, name="Follow up")
    one = writer.g(f"/form-responses/{theirs.id}")

    refused = await client.patch(
        one, headers=member.headers, json={"tag_ids": [tag.id]}
    )
    assert refused.status_code == 403
    tagged = await client.patch(one, headers=writer.headers, json={"tag_ids": [tag.id]})
    assert tagged.status_code == 200, tagged.text
    assert [t["name"] for t in tagged.json()["tags"]] == ["Follow up"]

    mine = await client.get(
        writer.g(f"/forms/{form.id}/responses"),
        headers=writer.headers,
        params={"mine": True},
    )
    assert [r["respondent_id"] for r in mine.json()["items"]] == [writer.user.id]
    read = await client.get(writer.g(f"/forms/{form.id}"), headers=writer.headers)
    assert read.json()["description"] == ""
