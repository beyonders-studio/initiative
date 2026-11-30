"""A form exports as its envelope, with its published versions and the
responses to them, or as a spreadsheet with a row per response."""

import csv
import io
from datetime import UTC, datetime

from httpx2 import AsyncClient
from openpyxl import load_workbook
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.user_display import handle_of
from app.models.platform.guild import CommunityRole
from app.models.tenant.form import Form, FormAnswersPer, FormVersion
from app.models.tenant.metadata import MetadataType, MetadataValue
from app.models.tenant.task import Task
from app.services.export import limits as export_limits
from app.testing import (
    create_form,
    create_form_response,
    create_form_version,
    create_task,
    enable_all_tools,
)

_TEAMS = [
    {"value": "ops", "label": "Operations"},
    {"value": "eng", "label": "Engineering"},
]


def question_ids(version: FormVersion) -> dict[str, int]:
    """A version's questions' definition ids, by question key."""
    return {
        question["key"]: question["property_id"]
        for section in version.questions
        for question in section["questions"]
    }


async def form_with_two_versions(session: AsyncSession, a, b) -> tuple[Form, Task]:
    """A form ``a`` owns that was published twice, and the task ``b``'s
    answers are about. The first version asked a name and a team; the second
    renamed the name question and asked who referred them, for a signature
    and, in a section shown to engineers, when they start. ``a`` answered the
    first about the initiative, ``b`` the second about the task, naming ``a``
    and signing it. The responses to the first no longer count."""
    form = await create_form(
        session,
        a.initiative,
        a.user,
        name="Intake",
        description="Tell us about you.",
        counts_from_version=2,
        edit_after_submit=True,
        answers_per=FormAnswersPer.person,
    )
    task = await create_task(session, a.project, title="Onboard Bea")
    first = await create_form_version(
        session,
        form,
        a.user,
        questions=[
            {
                "key": "name",
                "name": "Your name",
                "type": MetadataType.text,
                "required": True,
                "help": "As it should appear",
            },
            {
                "key": "team",
                "name": "Team",
                "type": MetadataType.select,
                "options": _TEAMS,
            },
        ],
    )
    second = await create_form_version(
        session,
        form,
        a.user,
        questions=[
            {
                "key": "name",
                "name": "Full name",
                "type": MetadataType.text,
                "required": True,
            },
            {
                "key": "team",
                "name": "Team",
                "type": MetadataType.select,
                "options": _TEAMS,
            },
            {
                "key": "referrer",
                "name": "Who referred you?",
                "type": MetadataType.user_reference,
            },
            {"key": "sign", "name": "Sign here", "type": MetadataType.signature},
            {"key": "start", "name": "Start date", "type": MetadataType.date},
        ],
        show_when={"question": "team", "options": ["eng"]},
    )
    asked_first, asked_second = question_ids(first), question_ids(second)
    await create_form_response(
        session,
        form,
        a.user,
        version=first,
        answers={asked_first["name"]: "Ada", asked_first["team"]: "ops"},
        subject_kind="initiative",
        subject_id=a.initiative.id,
    )
    response = await create_form_response(
        session,
        form,
        b.user,
        version=second,
        answers={
            asked_second["name"]: "Bea Lee",
            asked_second["team"]: "eng",
            asked_second["referrer"]: a.user.id,
            asked_second["start"]: "2026-12-01",
        },
        subject_kind="task",
        subject_id=task.id,
    )
    session.add(
        MetadataValue(
            entity_type="form_response",
            entity_id=response.id,
            property_id=asked_second["sign"],
            value_text="Bea Lee",
            value_user_id=b.user.id,
            value_datetime=datetime.now(UTC),
        )
    )
    await session.commit()
    return form, task


async def _actors(session: AsyncSession, acting_user):
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    await enable_all_tools(session, a.initiative)
    return a, b


async def _export(client: AsyncClient, a, form: Form, fmt: str):
    resp = await client.get(
        a.g("/exports/form"),
        headers=a.headers,
        params={"ids": [form.id], "format": fmt},
    )
    assert resp.status_code == 200, resp.text
    return resp


async def test_a_form_exports_its_versions_and_the_responses_to_them(
    client: AsyncClient, acting_user, session: AsyncSession, monkeypatch
):
    """Each published version comes with its sections, and each question
    with what it asks in full; each response names itself by its ref, its
    version by number, its respondent by handle, and each answer by its
    question's key. The form is as big as its responses."""
    a, b = await _actors(session, acting_user)
    form, task = await form_with_two_versions(session, a, b)

    envelope = (await _export(client, a, form, "json")).json()

    assert envelope["type"] == "initiative-form"
    assert (envelope["name"], envelope["description"]) == (
        "Intake",
        "Tell us about you.",
    )
    assert {
        key: envelope[key]
        for key in (
            "one_per_person",
            "edit_after_submit",
            "answers_per",
            "counts_from_version",
        )
    } == {
        "one_per_person": True,
        "edit_after_submit": True,
        "answers_per": "person",
        "counts_from_version": 2,
    }
    first, second = envelope["versions"]
    assert [first["version_number"], second["version_number"]] == [1, 2]
    (asked,) = first["sections"]
    name, team = asked["questions"]
    assert (name["key"], name["required"], name["help"]) == (
        "name",
        True,
        "As it should appear",
    )
    assert (name["definition"]["name"], name["definition"]["type"]) == (
        "Your name",
        "text",
    )
    assert [o["value"] for o in team["definition"]["options"]] == ["ops", "eng"]
    assert [q["key"] for s in second["sections"] for q in s["questions"]] == [
        "name",
        "team",
        "referrer",
        "sign",
        "start",
    ]
    assert second["sections"][1]["show_when"] == {
        "question": "team",
        "options": ["eng"],
    }

    ada, bea = envelope["responses"]
    assert (ada["respondent_handle"], ada["version_number"]) == (
        handle_of(a.user),
        1,
    )
    assert ada["submitted_at"] is not None
    assert ada["subject_ref"] == f"initiative:{a.initiative.id}"
    assert ada["answers"] == {
        "name": {
            "property_name": "Your name",
            "property_type": "text",
            "value_text": "Ada",
        },
        "team": {
            "property_name": "Team",
            "property_type": "select",
            "value_text": "ops",
        },
    }
    assert (bea["respondent_handle"], bea["version_number"]) == (
        handle_of(b.user),
        2,
    )
    assert bea["subject_ref"] == f"task:{task.id}"
    assert bea["answers"]["referrer"]["value_handle"] == handle_of(a.user)
    assert bea["answers"]["start"]["value_text"] == "2026-12-01"
    assert bea["answers"]["sign"]["value_name"] == "Bea Lee"
    assert all(r["external_ref"].startswith("form_response:") for r in (ada, bea))
    assert ada["external_ref"] != bea["external_ref"]

    monkeypatch.setattr(export_limits, "EXPORT_MAX_ROWS", 1)
    resp = await client.get(
        a.g("/exports/form"),
        headers=a.headers,
        params={"ids": [form.id], "format": "json"},
    )
    assert (resp.status_code, resp.json()["detail"]) == (400, "EXPORT_TOO_LARGE")


async def test_a_forms_spreadsheet_is_a_row_per_response(
    client: AsyncClient, acting_user, session: AsyncSession
):
    """One column per question any version asked, headed by the question as
    it was last asked; each answer as its type reads; a response to a version
    that no longer counts says so. The workbook holds the same table."""
    a, b = await _actors(session, acting_user)
    form, _ = await form_with_two_versions(session, a, b)

    sheet = list(
        csv.reader(
            io.StringIO((await _export(client, a, form, "csv")).text.removeprefix("﻿"))
        )
    )
    header = [
        "Respondent",
        "Version",
        "Submitted",
        "Status",
        "Full name",
        "Team",
        "Who referred you?",
        "Sign here",
        "Start date",
    ]
    assert sheet[0] == header
    ada, bea = sheet[1:]
    assert all(row[2] for row in (ada, bea))
    assert ada[:2] + ada[3:] == [
        handle_of(a.user),
        "1",
        "No longer counts",
        "Ada",
        "Operations",
        "",
        "",
        "",
    ]
    assert bea[:2] + bea[3:7] + bea[8:] == [
        handle_of(b.user),
        "2",
        "Submitted",
        "Bea Lee",
        "Engineering",
        handle_of(a.user),
        "2026-12-01",
    ]
    assert bea[7].startswith("Signed by Bea Lee")

    workbook = load_workbook(
        io.BytesIO((await _export(client, a, form, "xlsx")).content)
    )
    rows = list(workbook.active.iter_rows(values_only=True))
    assert workbook.active.title == "Intake"
    assert list(rows[0]) == header
    assert [row[0] for row in rows[1:]] == [handle_of(a.user), handle_of(b.user)]
