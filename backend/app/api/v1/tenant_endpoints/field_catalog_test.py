"""What a client is told it may write.

Two answers describe the query surface without reading anybody's rows: the
fields of a dataset, and the words a statement may contain. Both exist so that
a client helping somebody write a query offers exactly what the validator
accepts — so what is worth testing is not the contents of either list but that
neither can drift from the thing it describes.
"""

from types import SimpleNamespace
from typing import Any

import pytest
from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.v1.tenant_endpoints import field_catalog
from app.core.messages import PluginMessages
from app.core.tool_set import BUILTIN_TOOLS
from app.models.platform.guild import CommunityRole
from app.services.fields.registry import dataset_names
from app.services.query.resolve import PLUGIN, SHEET, QueryError, resolve
from app.testing import guild_url, install_tool_plugin
from app.testing.plugin_clients import install_headers, install_plugin


def read_query_vocabulary() -> Any:
    """The vocabulary of a community with only the built-in tools."""
    context: Any = SimpleNamespace(tools=BUILTIN_TOOLS)
    return field_catalog.read_query_vocabulary(context)


class TestTheVocabularyIsTheValidatorsOwn:
    def test_every_function_offered_is_one_the_validator_accepts(self):
        """Called with an argument each takes, so a refusal here is the name
        being unknown rather than the call being wrong. ``sheet`` is called
        where it is written, in ``FROM``."""
        calls = {
            "count": "count(*)",
            "now": "now()",
            "concat": "concat(title, title)",
            "date_trunc": "date_trunc('day', created_at)",
            "extract": "extract(YEAR FROM created_at)",
            "round": "round(position)",
        }
        for function in read_query_vocabulary().functions:
            call = calls.get(function, f"{function}(position)")
            sql = {
                SHEET: "SELECT region FROM sheet('Budget')",
                PLUGIN: "SELECT status FROM plugin('acme.shop', 'orders')",
            }.get(function, f"SELECT {call} AS v FROM tasks")
            try:
                resolve(sql)
            except QueryError as refused:
                pytest.fail(f"{function} is offered but refused: {refused}")

    def test_a_function_it_does_not_offer_is_refused(self):
        """The other direction: the list is the whole of what is accepted, not
        a helpful subset of something wider."""
        assert "pg_sleep" not in read_query_vocabulary().functions
        with pytest.raises(QueryError):
            resolve("SELECT pg_sleep(10) AS v FROM tasks")


class TestReadingIt:
    async def test_a_member_reads_the_vocabulary_and_a_datasets_fields(
        self, client, acting_user
    ):
        """Neither is public, and a dataset nobody declared is not found."""
        actor = await acting_user(guild_role=CommunityRole.member)
        response = await client.get(actor.g("/query/vocabulary"), headers=actor.headers)
        assert response.status_code == 200
        body = response.json()
        assert "tasks" in body["datasets"]
        assert "date_trunc" in body["functions"]
        assert (await client.get(actor.g("/query/vocabulary"))).status_code == 401

        response = await client.get(actor.g("/fields/tasks"), headers=actor.headers)
        assert response.status_code == 200
        body = response.json()
        assert body["dataset"] == "tasks"
        assert {field["name"] for field in body["fields"]} >= {"title", "priority"}
        response = await client.get(actor.g("/fields/pg_shadow"), headers=actor.headers)
        assert response.status_code == 404
        assert response.json()["detail"] == "QUERY_UNKNOWN_RELATION"

    async def test_it_is_read_inside_a_community_its_reader_is_in(
        self, client, acting_user
    ):
        actor = await acting_user(guild_role=CommunityRole.member)
        stranger = await acting_user(guild_role=CommunityRole.member)
        for path in ("/query/vocabulary", "/fields/tasks"):
            response = await client.get(actor.g(path), headers=stranger.headers)
            assert response.status_code == 403, path

    async def test_an_installed_tools_datasets_are_offered_there_alone(
        self, client: AsyncClient, session: AsyncSession, acting_user
    ):
        """A tool plug-in's datasets are its community's: listed and described
        where it is installed, and not found anywhere else."""
        member = await acting_user(guild_role=CommunityRole.member, initiative=True)
        await session.commit()
        seat = await acting_user(
            guild=member.guild, guild_role=CommunityRole.superadmin
        )
        await install_tool_plugin(client, session, seat)
        elsewhere = await acting_user(guild_role=CommunityRole.member)

        vocabulary = await client.get(
            member.g("/query/vocabulary"), headers=member.headers
        )
        assert vocabulary.status_code == 200
        installed = set(vocabulary.json()["datasets"]) - set(dataset_names())
        assert installed, "the installed tool brings no dataset"

        for name in installed:
            response = await client.get(
                member.g(f"/fields/{name}"), headers=member.headers
            )
            assert response.status_code == 200, response.text
            assert response.json()["dataset"] == name
            assert response.json()["fields"], name

            response = await client.get(
                elsewhere.g(f"/fields/{name}"), headers=elsewhere.headers
            )
            assert response.status_code == 404, name

        response = await client.get(
            elsewhere.g("/query/vocabulary"), headers=elsewhere.headers
        )
        assert set(response.json()["datasets"]) == set(dataset_names())


async def test_a_plug_in_reads_a_kinds_fields_with_its_tools_read(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """What a plug-in narrowing a list asks first: which fields it takes."""
    installed = await install_plugin(
        session, acting_user, role_session, granted=["projects:read", "files:read"]
    )
    url = guild_url(installed.guild.id, "/fields/tasks")

    refused = await client.get(url, headers=install_headers(installed, ["files:read"]))
    assert refused.status_code == 403
    assert refused.json()["detail"] == PluginMessages.SCOPE_REQUIRED

    read = await client.get(url, headers=install_headers(installed, ["projects:read"]))
    assert read.status_code == 200, read.text
    assert "status_category" in {field["name"] for field in read.json()["fields"]}
