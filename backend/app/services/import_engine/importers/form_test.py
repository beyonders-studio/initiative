"""A form exported and imported comes back with its published versions, their
questions and the answers given to them, placed on the people the target
initiative has; a file that breaks the builder's rules is refused."""

from datetime import date

import pytest
from httpx2 import AsyncClient
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import ImportEngineMessages
from app.core.user_display import handle_of
from app.models.platform.guild import CommunityRole
from app.models.tenant.form import Form, FormAnswersPer, FormResponse, FormVersion
from app.models.tenant.metadata import MetadataDefinition
from app.services.export.adapters.form_test import (
    _actors,
    _export,
    form_with_two_versions,
)
from app.services.tenant import metadata as metadata_service
from app.services.tenant.forms import sections_of
from app.testing import (
    create_form_response,
    create_initiative,
    create_initiative_member,
    enable_all_tools,
    route_session_to_guild,
)


async def _import(client: AsyncClient, a, envelope: dict, initiative_id: int):
    return await client.post(
        a.g("/imports/envelope"),
        headers=a.headers,
        json={"initiative_id": initiative_id, "envelope": envelope},
    )


async def test_a_form_comes_back_with_its_versions_questions_and_answers(
    client: AsyncClient, acting_user, session: AsyncSession
):
    """Both versions come back published under their numbers, each question
    with its key, wording, help and options, and each response on its
    version with its answers, about the initiative it was imported into. A
    response from somebody the target does not have is left out and named; a
    signature is not given again; what a response was about that the import
    did not carry is let go."""
    a, b = await _actors(session, acting_user)
    form, _ = await form_with_two_versions(session, a, b)
    # Somebody only the form's own initiative has.
    c = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    await create_form_response(session, form, c.user)
    target = await create_initiative(session, a.guild, a.user, name="Import Target")
    await create_initiative_member(session, target, b.user)
    await enable_all_tools(session, target)

    envelope = (await _export(client, a, form, "json")).json()
    resp = await _import(client, a, envelope, target.id)

    assert resp.status_code == 201, resp.text
    result = resp.json()["result"]
    assert {key: result["created"][key] for key in ("forms", "versions")} == {
        "forms": 1,
        "versions": 2,
    }
    assert result["created"]["responses"] == 2
    assert result["failed"] == {"responses": 1}
    assert result["unmatched_handles"] == [handle_of(c.user)]
    assert sorted(result["warnings"]) == [
        "signatures_left_out:1",
        "subjects_left_out:1",
    ]

    await route_session_to_guild(session, a.guild.id)
    restored = (
        await session.exec(select(Form).where(Form.initiative_id == target.id))
    ).one()
    assert (restored.name, restored.description) == ("Intake", "Tell us about you.")
    assert (
        restored.counts_from_version,
        restored.edit_after_submit,
        restored.answers_per,
    ) == (2, True, FormAnswersPer.person)
    versions = (
        await session.exec(
            select(FormVersion)
            .where(FormVersion.form_id == restored.id)
            .order_by(col(FormVersion.version_number))
        )
    ).all()
    assert [v.version_number for v in versions] == [1, 2]
    assert all(v.published_at is not None for v in versions)
    definitions = {
        definition.id: definition
        for definition in (
            await session.exec(
                select(MetadataDefinition).where(
                    col(MetadataDefinition.form_version_id).in_(
                        [v.id for v in versions]
                    )
                )
            )
        ).all()
    }
    assert {d.initiative_id for d in definitions.values()} == {None}
    first, second = (sections_of(v) for v in versions)
    name = first[0].questions[0]
    assert (name.key, name.required, name.help) == (
        "name",
        True,
        "As it should appear",
    )
    assert definitions[name.property_id].name == "Your name"
    team = definitions[first[0].questions[1].property_id]
    assert [o["value"] for o in team.options or []] == ["ops", "eng"]
    assert [
        (q.key, definitions[q.property_id].name)
        for section in second
        for q in section.questions
    ] == [
        ("name", "Full name"),
        ("team", "Team"),
        ("referrer", "Who referred you?"),
        ("sign", "Sign here"),
        ("start", "Start date"),
    ]
    assert second[1].show_when is not None
    assert (second[1].show_when.question, second[1].show_when.options) == (
        "team",
        ["eng"],
    )

    responses = (
        await session.exec(
            select(FormResponse)
            .where(FormResponse.form_id == restored.id)
            .order_by(col(FormResponse.created_at))
        )
    ).all()
    assert [(r.respondent_id, r.form_version_id) for r in responses] == [
        (a.user.id, versions[0].id),
        (b.user.id, versions[1].id),
    ]
    assert [(r.subject_kind, r.subject_id) for r in responses] == [
        ("initiative", target.id),
        (None, None),
    ]
    assert all(r.submitted_at is not None for r in responses)
    answers = await metadata_service.summaries_by_id(
        session, "form_response", [r.id for r in responses], answers=True
    )
    ada, bea = ({s.name: s.value for s in answers[r.id]} for r in responses)
    assert ada == {"Your name": "Ada", "Team": "ops"}
    assert bea["Who referred you?"]["id"] == a.user.id
    assert {key: bea[key] for key in ("Full name", "Team", "Start date")} == {
        "Full name": "Bea Lee",
        "Team": "eng",
        "Start date": date(2026, 12, 1),
    }
    assert "Sign here" not in bea


@pytest.mark.parametrize(
    "break_it",
    [
        # A section shown on a question that is not a choice.
        lambda env: env["versions"][1]["sections"][1].update(
            show_when={"question": "name", "options": ["x"]}
        ),
        # A response to a version the file does not carry.
        lambda env: env["responses"][0].update(version_number=7),
        # The same question asked twice in one version.
        lambda env: env["versions"][0]["sections"][0]["questions"].append(
            env["versions"][0]["sections"][0]["questions"][0]
        ),
    ],
    ids=["show_when", "version", "duplicate_key"],
)
async def test_a_form_the_builder_would_refuse_is_not_imported(
    client: AsyncClient, acting_user, session: AsyncSession, break_it
):
    a, b = await _actors(session, acting_user)
    form, _ = await form_with_two_versions(session, a, b)
    envelope = (await _export(client, a, form, "json")).json()
    break_it(envelope)

    resp = await _import(client, a, envelope, a.initiative.id)

    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == ImportEngineMessages.IMPORT_INVALID_ENVELOPE
