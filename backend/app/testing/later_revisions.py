"""The revisions after ``20261027_0550`` that reshape tables older revisions
touch, for a test that runs an older revision on today's schema.

Such a test takes these off one guild schema first, newest first, and puts
them back last, oldest first. A new revision that reshapes a table an older
revision's test reaches is added to ``NEWEST`` here, once, rather than to every
such test.

Putting them back ends with ``public.relationship_kind_code`` as boot renders
it (``app.db.kind_codes``): an older revision's conversion restates it as that
revision left it, and it is one function for the whole database.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

from sqlalchemy import text

from alembic import op
from app.db.guest_access import GUEST_OWN_GRANTS_POLICY, GUEST_ROWS_POLICY
from app.db.kind_codes import kind_code_sql

_VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"

#: Oldest first.
LATER: tuple[str, ...] = (
    "20261030_0563_assignment_and_reaction_lines_are_one_table.py",
    "20261030_0564_imports_and_exports_are_data_jobs.py",
    "20261030_0567_an_initiatives_role_permissions_are_rules.py",
    "20261030_0568_a_community_sets_its_initiatives_defaults.py",
    "20261031_0573_a_rules_initiative_is_the_communitys.py",
    "20261105_0581_queues_are_projects.py",
    "20261105_0582_contacts.py",
    "20261106_0583_roles_take_the_contacts_pair.py",
)

#: The revisions that reshape tables every older revision writes, oldest
#: first: who made a row and the triggers that stamp it, a plug-in's rows in
#: ``initiative_rules``, each tool's switch leaving ``initiatives`` for
#: ``initiative_rules``, a comment naming its subject as a pair, Counters
#: becoming a plug-in, Forms, the forms asked on joining, an invite's grants
#: table taking the name ``invite_grants``, and the initiative's fields
#: becoming tags, with properties owned by a tool, whose tables then take
#: their name. A test running an older
#: revision takes the ones after it off around it (:func:`step_newest`).
NEWEST: tuple[str, ...] = (
    "20261109_0591_who_made_it.py",
    "20261109_0592_every_author_is_stamped.py",
    "20261110_0606_plug_ins_answer_to_the_communitys_roles.py",
    "20261118_0613_each_tools_switch_is_a_rule.py",
    "20261118_0614_comments_name_their_subject_as_a_pair.py",
    "20261119_0619_counters_become_a_plug_in.py",
    "20261130_0628_forms.py",
    "20261130_0629_roles_take_the_forms_pair.py",
    "20261130_0630_forms_asked_on_joining.py",
    "20261130_0631_forms_hold_their_shape.py",
    "20261207_0654_an_invite_names_where_it_leads.py",
    "20261226_0677_tags_take_the_initiatives_fields.py",
    "20261226_0678_properties_are_named_properties.py",
)


def load_revision(name: str) -> ModuleType:
    """The revision ``alembic/versions/<name>`` as a module, named with or
    without its ``.py``."""
    path = _VERSIONS / f"{name.removesuffix('.py')}.py"
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _steps(bind: Any, *, forward: bool) -> list[Callable[[], None]]:
    batched, data_jobs, rules, defaults, claims, queues, contacts, pair = (
        load_revision(name) for name in LATER
    )
    if forward:
        return [
            lambda: batched._upgrade(bind),
            data_jobs._upgrade_schema,
            rules._upgrade,
            defaults._upgrade,
            claims._create,
            lambda: queues._upgrade_schema(bind),
            contacts._apply_upgrade,
            pair._upgrade,
            lambda: step_newest(forward=True),
            lambda: restate_kind_code(bind),
        ]
    return [
        lambda: step_newest(forward=False),
        pair._downgrade,
        contacts._apply_downgrade,
        lambda: queues._downgrade_schema(bind),
        claims._drop,
        defaults._downgrade,
        rules._downgrade,
        data_jobs._downgrade_schema,
        lambda: batched._downgrade(bind),
    ]


def _one_schema(revision: ModuleType, *, forward: bool) -> Callable[[], None]:
    """A revision's step for one schema, by either name it gives it."""
    name = "upgrade" if forward else "downgrade"
    return getattr(revision, f"_apply_{name}", None) or getattr(revision, f"_{name}")


def _drop_guest_policies() -> None:
    """Drop the guest policies (``app.db.guest_access``) on the schema the
    search path leads with. They read columns older revisions drop, and a
    start renders them again."""
    bind = op.get_bind()
    for table, policy in bind.execute(
        text(
            "SELECT tablename, policyname FROM pg_policies"
            " WHERE schemaname = current_schema() AND policyname IN (:rows, :own)"
        ),
        {"rows": GUEST_ROWS_POLICY, "own": GUEST_OWN_GRANTS_POLICY},
    ).all():
        op.execute(f'DROP POLICY "{policy}" ON "{table}"')


def step_newest(*, forward: bool, after: str = "") -> None:
    """Take the revisions of :data:`NEWEST` later than revision ``after`` (all
    of them by default) off the schema the search path leads with
    (``forward=False``), newest first, or put them back. Run inside an alembic
    ``Operations`` context."""
    revisions = [
        revision
        for revision in (load_revision(name) for name in NEWEST)
        if revision.revision > after
    ]
    if forward:
        for revision in revisions:
            _one_schema(revision, forward=True)()
    else:
        _drop_guest_policies()
        for revision in reversed(revisions):
            _one_schema(revision, forward=False)()


def restate_kind_code(bind: Any) -> None:
    """Restate ``public.relationship_kind_code`` as boot renders it, after a
    test has run a revision that restates it as that one left it."""
    bind.exec_driver_sql(kind_code_sql())


def step_later_revisions(bind: Any, schema: str, *, forward: bool) -> None:
    """Take :data:`LATER` off ``schema`` (``forward=False``) or put them back.
    Run inside an alembic ``Operations`` context on ``bind``."""
    for step in _steps(bind, forward=forward):
        bind.execute(
            text("SELECT set_config('search_path', :sp, true)"),
            {"sp": f"{schema}, public"},
        )
        step()


def later_revisions(schema: str, *, forward: bool) -> Callable[[Any], None]:
    """:func:`step_later_revisions` as its own step, for ``session.run_sync``."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    def apply(sync_session: Any) -> None:
        bind = sync_session.connection()
        with Operations.context(MigrationContext.configure(bind)):
            step_later_revisions(bind, schema, forward=forward)

    return apply
