"""Move a deployment to a newer PostgreSQL with ``docker-compose.example.yml``.

As a self-hoster does it: a release runs on the older PostgreSQL from the
compose file of its day, the new compose file takes its place, and
``docker compose up`` upgrades the database. Fails when:

* an upgrade PostgreSQL refuses does not leave the database as it was, still
  served by the old compose file;
* the upgraded database has a different number of rows in any table, or its
  structure, roles or privileges differ from before;
* the app does not become ready on it;
* the copy taken first is missing.

The app is already this tree's before PostgreSQL moves, so whatever differs
after is the move's; ``upgrade_from_release.py`` checks the app's own upgrade.

Usage, from ``backend/`` with ports 5432 and 8173 free::

    docker build -t initiative:ci ..
    python scripts/upgrade_postgres.py --image initiative:ci --from 17 --to 18
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

import asyncpg
from upgrade_from_release import (
    DATABASE,
    OFFLINE_REGISTRY,
    RELEASE_IMAGE,
    REPO,
    _differences,
    _environment,
    _fail,
    _get,
    _normalize,
    _release_image,
    _release_tags,
    _row_counts,
    _run,
    _schemas,
    seed_release,
)

SERVER = "postgresql://initiative:initiative@localhost:5432"
#: The last release whose compose file names PostgreSQL 17.
LAST_ON_17 = "v0.86.1"
SECRET_KEY = "3b9c63094f48ae5b21e23a9d6d34a8e6f1f1f24cb0a44c84a25e36c9d4a7f1d2"


def _compose_file(major: int) -> str:
    """The compose file that runs PostgreSQL ``major``: the one 17 shipped
    with, or this tree's, moved to ``major`` as a later release would."""
    if major == 17:
        return subprocess.run(
            ["git", "show", f"{LAST_ON_17}:docker-compose.example.yml"],
            cwd=REPO,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    text = (REPO / "docker-compose.example.yml").read_text()
    if f"image: postgres:{major}\n" in text:
        return text
    text, servers = re.subn(r"image: postgres:\d+", f"image: postgres:{major}", text)
    text, upgrades = re.subn(
        r"initiative:postgres-upgrade-\d+", f"initiative:postgres-upgrade-{major}", text
    )
    assert (servers, upgrades) == (1, 1), "the compose file's images have moved"
    return text


def _build_upgrade(major: int) -> None:
    """The image the compose file for ``major`` upgrades with, from this tree."""
    _run(
        ["docker", "build", "-t", f"{RELEASE_IMAGE}:postgres-upgrade-{major}"]
        + ["--build-arg", f"BASE=pgautoupgrade/pgautoupgrade:{major}-trixie"]
        + ["packaging/postgres-upgrade"],
        cwd=REPO,
    )


class Install:
    """A folder holding a compose file, as a self-hoster has."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        (folder / ".env").write_text(
            f"POSTGRES_PASSWORD=initiative\nSECRET_KEY={SECRET_KEY}\n"
        )

    def use(self, major: int, image: str) -> None:
        (self.folder / "docker-compose.yml").write_text(_compose_file(major))
        (self.folder / "docker-compose.override.yml").write_text(
            json.dumps(
                {
                    "services": {
                        "db": {"ports": ["127.0.0.1:5432:5432"]},
                        "initiative": {
                            "image": image,
                            "environment": {
                                "MARKETPLACE_REGISTRY_URL": OFFLINE_REGISTRY
                            },
                        },
                    }
                }
            )
        )

    def compose(self, *args: str) -> None:
        _run(["docker", "compose", *args], cwd=self.folder)

    def start(self) -> None:
        self.compose("up", "-d")
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            try:
                status, body = _get("/api/v1/readyz")
                if status == 200 and json.loads(body)["status"] == "ok":
                    return
            except OSError, ValueError:
                pass
            time.sleep(2)
        _fail("The app did not become ready", [])

    def copies(self) -> set[str]:
        """The copies taken, listed as root, who owns them."""
        listed = subprocess.run(
            ["docker", "compose", "run", "--rm", "-T", "--no-deps"]
            + ["--entrypoint", "ls", "db-upgrade", "/backups"],
            cwd=self.folder,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        return {name for name in listed.split() if name.startswith("before-postgres-")}


def _respelled(value: str) -> str:
    """A catalog record with its expressions in one spelling: the upgrade has
    PostgreSQL read each one again, which moves the casts of a string array."""
    return repr(
        [
            _normalize("constraint", item) if isinstance(item, str) else item
            for item in ast.literal_eval(value)
        ]
    )


async def _execute(statement: str) -> None:
    conn = await asyncpg.connect(f"{SERVER}/{DATABASE}")
    try:
        await conn.execute(statement)
    finally:
        await conn.close()


async def _state() -> tuple[int, dict[str, int], dict[str, dict[str, str]]]:
    conn = await asyncpg.connect(f"{SERVER}/{DATABASE}")
    try:
        major = conn.get_server_version().major
    finally:
        await conn.close()
    shapes = await _schemas(SERVER)
    # PostgreSQL 18 began listing each NOT NULL as a constraint. Every column's
    # own record says whether it is one, on every version.
    shapes = {
        name: {
            key: _respelled(value)
            for key, value in shape.items()
            if not (key.startswith("constraint ") and value.startswith("['NOT NULL "))
        }
        for name, shape in shapes.items()
    }
    return major, await _row_counts(SERVER), shapes


def _check(label: str, major: int, before: tuple, after: tuple) -> None:
    names = ("after", "before")
    problems = [] if after[0] == major else [f"PostgreSQL {after[0]} is serving"]
    problems += _differences(
        "rows",
        {table: str(count) for table, count in after[1].items()},
        {table: str(count) for table, count in before[1].items()},
        names,
    )
    for schema in sorted(before[2].keys() | after[2].keys()):
        problems += _differences(
            schema, after[2].get(schema, {}), before[2].get(schema, {}), names
        )
    if problems:
        _fail(label, problems)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--image", required=True, help="this tree's image")
    parser.add_argument("--from", dest="old", type=int, required=True)
    parser.add_argument("--to", dest="new", type=int, required=True)
    args = parser.parse_args()
    os.environ["SECRET_KEY"] = SECRET_KEY

    for major in {args.old, args.new} - {17}:
        _build_upgrade(major)
    release = _release_tags()[-1]
    with tempfile.TemporaryDirectory(prefix="upgrade-postgres-") as folder:
        install = Install(Path(folder))
        try:
            install.use(args.old, _release_image(release))
            install.start()
            seed_release(release, _environment(SERVER, one_url=True))
            install.use(args.old, args.image)
            install.start()

            # pg_upgrade refuses a column of this type.
            asyncio.run(_execute("CREATE TABLE public.refused (made_by regproc)"))
            install.compose("stop", "initiative")
            before = asyncio.run(_state())
            install.use(args.new, args.image)
            refused = subprocess.run(
                ["docker", "compose", "up", "-d"], cwd=folder, check=False
            )
            if refused.returncode == 0:
                _fail("An upgrade PostgreSQL refuses did not stop the start", [])
            failed = install.copies()
            install.use(args.old, args.image)
            install.compose("up", "-d", "--wait", "db")
            _check(
                "A refused upgrade changed the database",
                args.old,
                before,
                asyncio.run(_state()),
            )

            asyncio.run(_execute("DROP TABLE public.refused"))
            before = asyncio.run(_state())
            install.use(args.new, args.image)
            install.compose("up", "-d", "--wait", "db")
            _check(
                f"PostgreSQL {args.old} to {args.new} changed the database",
                args.new,
                before,
                asyncio.run(_state()),
            )
            install.start()
            if len(failed) != 1 or len(install.copies() - failed) != 1:
                _fail("Each attempt should leave one copy", [*install.copies()])
        except BaseException:
            subprocess.run(
                ["docker", "compose", "logs", "--tail", "80"], cwd=folder, check=False
            )
            raise
        finally:
            install.compose("down", "-v", "--remove-orphans")
            # The containers' files are theirs, so one of them deletes them.
            _run(
                ["docker", "run", "--rm", "-v", f"{folder}:/install"]
                + ["--entrypoint", "find"]
                + [f"{RELEASE_IMAGE}:postgres-upgrade-{args.new}"]
                + ["/install", "-mindepth", "1", "-delete"],
                cwd=REPO,
            )
    print(f"PostgreSQL {args.old} to {args.new}: {release} kept everything.")


if __name__ == "__main__":
    main()
