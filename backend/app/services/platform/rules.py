"""The one read and write of the stored rules (``app.core.rules``).

A read fills in the default of every rule without a row. A community's value
counts only while it holds the option the rule needs, which every reader that
enforces a rule asks for (``applied``); the seat's own settings page reads
what it wrote whether or not it applies (``applied=False``).

A community's row says something of the whole community, of one member
(``user_id``), or of one initiative (``initiative_id``). For a member, their
own row wins over the community's. A rule's initiative rows are read and
written together, as the set its ``per_initiative`` field names.

:func:`community_rule_sql` is the same answer as a SQL expression, for a query
that has to ask it of many communities or members at once, and
:func:`platform_rule_sql` the deployment's, for a query that already reads
something else.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import Enum
from typing import Any

from sqlalchemy import and_, func, literal, or_
from sqlalchemy import select as sa_select
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import delete, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.login_methods import LoginMethod
from app.core.rules import (
    COMMUNITY_RULES,
    PLATFORM_RULES,
    SetBy,
    SignInRequirement,
    Slot,
    StoredRule,
    writers,
)
from app.db.query import ids_in
from app.db.request_context import RequestContext
from app.db.session import routed_context
from app.models.platform.rule import CommunityRule, PlatformRule
from app.services.platform import guild_entitlements

Values = dict[str, Any]


def _choice(rule: StoredRule, value: Any) -> Enum:
    """``value`` as the member of the enum its ``choice`` rule takes."""
    assert isinstance(rule.default, Enum)
    return type(rule.default)(value)


def _value(rule: StoredRule, row: PlatformRule | CommunityRule) -> Any:
    if rule.slot is Slot.choice:
        return _choice(rule, row.choice)
    if rule.slot is Slot.methods:
        methods = frozenset(LoginMethod(m) for m in row.methods or ())
        if isinstance(row, PlatformRule):
            return methods
        return SignInRequirement("required", row.provider_id, methods)
    return getattr(row, rule.slot.value)


def _slots(rule: StoredRule, value: Any) -> dict[str, Any]:
    """The columns a row of ``rule`` holding ``value`` sets."""
    if rule.slot is Slot.choice:
        return {"choice": _choice(rule, value).value}
    if rule.slot is Slot.methods:
        if isinstance(value, SignInRequirement):
            return {
                "methods": sorted(m.value for m in value.methods),
                "provider_id": value.provider_id,
            }
        return {"methods": sorted(m.value for m in value)}
    return {rule.slot.value: value}


#: The deployment's rules as ``session``'s open transaction read them, with
#: that transaction and the routing they were read under. Kept on
#: ``Session.info`` so concurrent requests never share one.
_PLATFORM_VALUES = "platform_rule_values"


def _routing(session: AsyncSession) -> RequestContext | None:
    """The routing ``session`` holds, or ``None`` before it is routed."""
    try:
        return routed_context(session)
    except RuntimeError:
        return None


async def platform_values(session: AsyncSession) -> Values:
    """Every rule the deployment keeps, each its own value or its default.

    Read once per transaction of ``session``, under one routing: a request
    that asks several questions of the rules (``/me`` asks three) reads the
    table once, and the next transaction reads it again, so a rule changed in
    between applies to it. A write through :func:`put` forgets what was read.
    Each caller gets its own copy, so none can change another's answer.
    """
    transaction = session.sync_session.get_transaction()
    routing = _routing(session)
    held = session.info.get(_PLATFORM_VALUES)
    if (
        transaction is not None
        and held is not None
        and held[0] is transaction
        and held[1] is routing
    ):
        return dict(held[2])
    values = {key: rule.default for key, rule in PLATFORM_RULES.items()}
    for row in (await session.exec(select(PlatformRule))).all():
        rule = PLATFORM_RULES.get(row.key)
        if rule is not None:
            values[row.key] = _value(rule, row)
    # The read itself opens a transaction where none was, so it is the one
    # the values belong to.
    transaction = session.sync_session.get_transaction()
    if transaction is not None:
        session.info[_PLATFORM_VALUES] = (transaction, routing, dict(values))
    return values


def platform_rule_sql(key: str) -> ColumnElement[Any]:
    """One of the deployment's rules as an expression, for a query that
    already reads something else."""
    rule = PLATFORM_RULES[key]
    found = (
        sa_select(getattr(PlatformRule, rule.slot.value))
        .where(PlatformRule.key == key)
        .scalar_subquery()
    )
    if rule.default is None:
        return found
    default = rule.default.value if isinstance(rule.default, Enum) else rule.default
    return func.coalesce(found, default)


async def community_values(
    session: AsyncSession,
    guild_ids: Iterable[int],
    *,
    applied: bool = True,
    own: bool = False,
) -> dict[int, Values]:
    """Every rule each community keeps, in one read.

    ``applied``: a value counts only while the community holds the option its
    rule needs, and is its default otherwise. ``own``: only what the community
    wrote itself, without the deployment's rows over it.
    """
    wanted = set(guild_ids)
    values = {
        gid: {
            **{key: rule.default for key, rule in COMMUNITY_RULES.items()},
            **{
                rule.per_initiative: frozenset()
                for rule in COMMUNITY_RULES.values()
                if rule.per_initiative
            },
        }
        for gid in wanted
    }
    if not wanted:
        return values
    options = {
        rule.entitlement for rule in COMMUNITY_RULES.values() if rule.entitlement
    }
    held_columns = [
        guild_entitlements.holds_option(CommunityRule.guild_id, option).label(
            option.value
        )
        for option in sorted(options)
    ]
    rows = (
        await session.exec(
            sa_select(CommunityRule, *held_columns).where(
                ids_in(CommunityRule.guild_id, wanted),
                CommunityRule.user_id.is_(None),  # type: ignore[union-attr]
                *([CommunityRule.set_by == SetBy.community.value] if own else []),
            )
        )
    ).all()
    # What the deployment holds: the rule, its initiatives and its parts.
    held_by_deployment = {
        (row.guild_id, row.key)
        for row, *_ in rows
        if row.set_by == SetBy.deployment.value
    }
    # The community's own rows first, so a deployment row for the same rule
    # is the one left standing.
    for row, *held in sorted(rows, key=lambda r: r[0].set_by == SetBy.deployment):
        rule = COMMUNITY_RULES.get(row.key)
        if rule is None:
            continue
        holds = dict(zip(sorted(options), held))
        if applied and rule.entitlement is not None and not holds[rule.entitlement]:
            continue
        if (row.guild_id, rule.part_of) in held_by_deployment:
            continue
        if row.initiative_id is None:
            values[row.guild_id][row.key] = _value(rule, row)
        elif rule.per_initiative and (row.guild_id, row.key) not in held_by_deployment:
            values[row.guild_id][rule.per_initiative] |= {row.initiative_id}
    return values


async def community_value(
    session: AsyncSession, guild_id: int, key: str, *, applied: bool = True
) -> Any:
    """One rule of one community."""
    return (await community_values(session, [guild_id], applied=applied))[guild_id][key]


def community_rule_sql(
    guild_id: Any, key: str, *, user_id: Any = None, applied: bool = True
) -> ColumnElement[Any]:
    """:func:`community_value` as an expression over ``guild_id``, or
    :func:`member_value` over ``guild_id`` and ``user_id``."""
    rule = COMMUNITY_RULES[key]
    stored = getattr(CommunityRule, rule.slot.value)
    subject = CommunityRule.user_id.is_(None)  # type: ignore[union-attr]
    if user_id is not None:
        subject = or_(subject, CommunityRule.user_id == user_id)
    conditions = [
        CommunityRule.guild_id == guild_id,
        CommunityRule.key == key,
        subject,
        CommunityRule.initiative_id.is_(None),  # type: ignore[union-attr]
    ]
    if applied and rule.entitlement is not None:
        conditions.append(guild_entitlements.holds_option(guild_id, rule.entitlement))
    found = (
        sa_select(stored)
        .where(and_(*conditions))
        # The deployment's row first, then the member's own.
        .order_by(
            CommunityRule.set_by != SetBy.deployment.value,
            CommunityRule.user_id.is_(None),  # type: ignore[union-attr]
        )
        .limit(1)
        .scalar_subquery()
    )
    if rule.default is None:
        return found
    return func.coalesce(found, rule.default)


async def member_value(
    session: AsyncSession,
    guild_id: int,
    user_id: int,
    key: str,
    *,
    applied: bool = True,
) -> Any:
    """One rule as it stands for one member: their own row, the community's,
    or the default."""
    return await session.scalar(
        sa_select(
            community_rule_sql(
                literal(guild_id), key, user_id=literal(user_id), applied=applied
            )
        )
    )


async def set_by_deployment(session: AsyncSession, guild_id: int) -> frozenset[str]:
    """The community's rules the deployment sets for the whole community that
    its seat could otherwise set, with the initiatives and parts each holds:
    shown to the seat, not changed by it."""
    keys = {
        key
        for key in (
            await session.exec(
                select(CommunityRule.key).where(
                    CommunityRule.guild_id == guild_id,
                    CommunityRule.set_by == SetBy.deployment.value,
                    CommunityRule.user_id.is_(None),  # type: ignore[union-attr]
                )
            )
        ).all()
        if key in COMMUNITY_RULES and SetBy.community in writers(COMMUNITY_RULES[key])
    }
    return frozenset(
        name
        for key, rule in COMMUNITY_RULES.items()
        for name in (key, rule.per_initiative)
        if name and (key in keys or rule.part_of in keys)
    )


def community_chose_sql(guild_id: Any, key: str) -> ColumnElement[bool]:
    """Whether the community's rule ``key``, said of the initiatives it
    picks, names any (:func:`put_initiatives`)."""
    return (
        sa_select(CommunityRule.id)
        .where(
            CommunityRule.guild_id == guild_id,
            CommunityRule.key == key,
            CommunityRule.initiative_id.is_not(None),  # type: ignore[union-attr]
        )
        .exists()
    )


async def put_initiatives(
    session: AsyncSession, guild_id: int, key: str, initiative_ids: frozenset[int]
) -> None:
    """Say the community's rule ``key`` of exactly these initiatives, as its
    seat: one row each, and none for any other."""
    await session.exec(
        delete(CommunityRule).where(  # type: ignore[arg-type]
            CommunityRule.guild_id == guild_id,
            CommunityRule.key == key,
            CommunityRule.initiative_id.is_not(None),  # type: ignore[union-attr]
        )
    )
    session.add_all(
        CommunityRule(
            guild_id=guild_id, key=key, initiative_id=initiative_id, enabled=True
        )
        for initiative_id in sorted(initiative_ids)
    )


async def put(
    session: AsyncSession,
    key: str,
    value: Any,
    *,
    guild_id: int | None = None,
    user_id: int | None = None,
    set_by: SetBy = SetBy.community,
) -> None:
    """Write one rule of the deployment, of ``guild_id``, or of one of its
    members, as the community or as the deployment (``set_by``). A value that
    is what the row would inherit removes it, so a rule that says nothing
    holds nothing: the default for the deployment and a community, and the
    community's own value for a member. The deployment's row of a rule the
    community also writes is kept at the default, which it holds the
    community to."""
    catalog = PLATFORM_RULES if guild_id is None else COMMUNITY_RULES
    rule = catalog[key]
    if guild_id is None:
        session.info.pop(_PLATFORM_VALUES, None)
    model = PlatformRule if guild_id is None else CommunityRule
    where = [model.key == key]
    if guild_id is not None:
        where += [
            CommunityRule.guild_id == guild_id,
            CommunityRule.user_id.is_(None)  # type: ignore[union-attr]
            if user_id is None
            else CommunityRule.user_id == user_id,
            CommunityRule.initiative_id.is_(None),  # type: ignore[union-attr]
            CommunityRule.set_by == set_by.value,
        ]
    inherited = rule.default
    if user_id is not None:
        # What the community says, this session's own writes included.
        await session.flush()
        inherited = await community_value(session, guild_id, key, applied=False)
    holds_the_default = set_by is SetBy.deployment and SetBy.community in writers(rule)
    if value == inherited and not holds_the_default:
        await session.exec(delete(model).where(*where))  # type: ignore[arg-type]
        return
    row = (await session.exec(select(model).where(*where))).one_or_none()
    if row is None:
        row = (
            PlatformRule(key=key)
            if guild_id is None
            else CommunityRule(
                guild_id=guild_id, key=key, user_id=user_id, set_by=set_by.value
            )
        )
    held = _slots(rule, value)
    for column in ("enabled", "amount", "choice", "methods", "provider_id"):
        if hasattr(row, column):
            setattr(row, column, held.get(column))
    session.add(row)
