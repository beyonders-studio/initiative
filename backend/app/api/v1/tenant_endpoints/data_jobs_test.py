from httpx2 import AsyncClient

from app.models.platform.guild import CommunityRole
from app.models.tenant.data_job import DataJobStatus
from app.services.storage import get_guild_storage
from app.testing import create_export_job, create_import_job


async def test_jobs_list_both_directions_and_each_is_acted_on_by_its_own(
    client: AsyncClient, acting_user, session
):
    """Imports and exports list together, newest first. An import's id names
    no export to download, and an export's names no import to cancel or
    confirm. An export from before the jobs shared one table has a new id,
    while its stored file still carries the one it was rendered under, and
    downloads by the name it was rendered with."""
    a = await acting_user(guild_role=CommunityRole.superadmin)
    key = "exports/7-Q3 Report.pdf"
    get_guild_storage(a.guild.id).write(
        key, b"%PDF-fake", content_type="application/pdf"
    )
    exported = await create_export_job(
        session,
        a.guild,
        a.user,
        status=DataJobStatus.done,
        file_ref=key,
        initiative_ids=[],
    )
    assert exported.id != 7
    imported = await create_import_job(
        session, a.guild, a.user, status=DataJobStatus.staged
    )

    jobs = (await client.get(a.g("/data-jobs"), headers=a.headers)).json()["items"]
    assert [(job["id"], job["direction"]) for job in jobs] == [
        (imported.id, "import"),
        (exported.id, "export"),
    ]

    download = await client.get(
        a.g(f"/exports/jobs/{imported.id}/download"), headers=a.headers
    )
    cancel = await client.delete(a.g(f"/imports/jobs/{exported.id}"), headers=a.headers)
    confirm = await client.post(
        a.g(f"/imports/jobs/{exported.id}/confirm"), headers=a.headers, json={}
    )
    assert (download.status_code, download.json()["code"]) == (
        404,
        "EXPORT_JOB_NOT_FOUND",
    )
    for resp in (cancel, confirm):
        assert (resp.status_code, resp.json()["code"]) == (
            404,
            "IMPORT_JOB_NOT_FOUND",
        )

    download = await client.get(
        a.g(f"/exports/jobs/{exported.id}/download"), headers=a.headers
    )
    assert download.status_code == 200
    assert "Q3%20Report.pdf" in download.headers["content-disposition"]
