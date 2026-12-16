"""A plug-in's state in a community, as the registration snapshot reads it.

Three things suspend a plug-in in a community: the owner suspending it
everywhere, staff suspending its install there, and being out of reach. Any of
them wins over the install's status; otherwise the status is the state.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import MappingProxyType

from sqlalchemy import update

from app.models.platform.plugin_install import PluginInstallStatus, PluginState
from app.models.platform.plugin_service_registration import (
    PluginAvailability,
    PluginServiceRegistration,
)
from app.services.marketplace import contract, registration_lookup
from app.services.marketplace.registration_lookup import RegistrationSnapshot
from app.testing import (
    create_guild,
    create_guild_plugin,
    create_marketplace_listing,
    create_plugin_service_registration,
    create_user,
    set_beta_communities,
    set_install_state,
)

GUILD = 7
OPERATIONS = 8
LISTING = "STATESNAPSHOT1"
PUBLIC_ID = "tests.states"
#: A listing uid the catalog takes, for a test that publishes one.
_RENAMED_LISTING = "RENAMEDAPP0001"


#: Out of reach: limited to the operations community, or beta with the
#: community off its list.
_OUT_OF_REACH = {
    "operations": PluginAvailability.operations,
    "beta": PluginAvailability.beta,
}


def _snapshot(
    *,
    suspension: str,
    status: PluginInstallStatus,
    availability: PluginAvailability | None = None,
    beta: frozenset[int] = frozenset({OPERATIONS}),
    everywhere: bool = False,
) -> RegistrationSnapshot:
    held = (
        PluginState.suspended if suspension == "install" else PluginState(status.value)
    )
    return RegistrationSnapshot(
        public_id=PUBLIC_ID,
        listing_uid=LISTING,
        base_url="https://plugin.example.test",
        page_origin=None,
        allowed_origins=(),
        keys=MappingProxyType({}),
        mandatory=False,
        suspended=suspension == "platform",
        live=suspension != "platform",
        availability=(
            availability or _OUT_OF_REACH.get(suspension, PluginAvailability.none)
        ).value,
        operations_guild_id=OPERATIONS,
        beta_communities=beta,
        beta_everywhere=everywhere,
        install_states=MappingProxyType(
            {} if held is PluginState.active else {GUILD: held}
        ),
    )


def test_a_suspension_wins_over_the_status_and_reach_follows_availability():
    for suspension in ["none", "platform", "install", "operations", "beta"]:
        for status in PluginInstallStatus:
            case = (suspension, status)
            snapshot = _snapshot(suspension=suspension, status=status)
            expected = (
                PluginState(status.value)
                if suspension == "none"
                else PluginState.suspended
            )
            assert snapshot.state_in(GUILD) is expected, case
            serving = expected in (PluginState.active, PluginState.read_only)
            assert snapshot.serves(GUILD) is serving, case
            assert snapshot.live_in(GUILD) is serving, case
            # Another community, with no install that is not plain active, is
            # only suspended by the registration itself.
            assert snapshot.state_in(GUILD + 100) is (
                PluginState.suspended
                if suspension in ("platform", *_OUT_OF_REACH)
                else PluginState.active
            ), case

    # Every community; the operations community; the beta list, nobody while
    # it is empty; a beta opened to every community, whatever its list.
    everyone = {GUILD, OPERATIONS}
    for availability, beta, everywhere, in_reach in [
        (PluginAvailability.none, frozenset(), False, everyone),
        (PluginAvailability.operations, frozenset({GUILD}), False, {OPERATIONS}),
        (PluginAvailability.beta, frozenset({GUILD}), False, {GUILD}),
        (PluginAvailability.beta, frozenset(), False, set()),
        (PluginAvailability.beta, frozenset({GUILD}), True, everyone),
    ]:
        snapshot = _snapshot(
            suspension="none",
            status=PluginInstallStatus.active,
            availability=availability,
            beta=beta,
            everywhere=everywhere,
        )
        for guild_id in (GUILD, OPERATIONS):
            assert snapshot.serves(guild_id) is (guild_id in in_reach), (
                availability,
                guild_id,
            )
        assert snapshot.serves(None) is (
            everywhere or availability is PluginAvailability.none
        )

    # The contract declares each availability.
    assert contract.enum("availability") == {
        value.value for value in PluginAvailability
    }


async def _installed(
    session,
    status: PluginInstallStatus,
    *,
    public_id: str = PUBLIC_ID,
    listing: str = LISTING,
):
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    plugin = await create_guild_plugin(
        session,
        guild,
        user,
        definition={"plugin_kind": "service", "service": {"public_id": public_id}},
        listing_uid=listing,
    )
    if status is not PluginInstallStatus.active:
        await set_install_state(session, guild.id, plugin.id, status=status.value)
    return guild, plugin


async def test_the_snapshot_reads_installs_beta_lists_and_listings(session):
    # It carries each install that is not plain active.
    await create_plugin_service_registration(
        session, public_id=PUBLIC_ID, listing_uid=LISTING
    )
    held, held_plugin = await _installed(session, PluginInstallStatus.on_hold)
    plain, _ = await _installed(session, PluginInstallStatus.active)
    read_only, _ = await _installed(session, PluginInstallStatus.read_only)
    suspended, suspended_plugin = await _installed(session, PluginInstallStatus.deleted)
    await set_install_state(session, suspended.id, suspended_plugin.id, suspended=True)

    snapshot = (await registration_lookup.load_registrations())[PUBLIC_ID]

    assert dict(snapshot.install_states) == {
        held.id: PluginState.on_hold,
        read_only.id: PluginState.read_only,
        suspended.id: PluginState.suspended,
    }
    assert snapshot.state_in(plain.id) is PluginState.active
    state = await registration_lookup.install_state(
        {"plugin_kind": "service", "service": {"public_id": PUBLIC_ID}},
        guild_id=held.id,
    )
    assert state.state is PluginState.on_hold and state.hidden
    assert not state.available

    await set_install_state(session, held.id, held_plugin.id, status="active")
    assert (await registration_lookup.load_registrations())[PUBLIC_ID].serves(held.id)

    # It carries a beta plug-in's list.
    beta = {"public_id": "tests.beta", "listing": "STATESNAPSHOT2"}
    await create_plugin_service_registration(
        session,
        public_id=beta["public_id"],
        listing_uid=beta["listing"],
        availability="beta",
    )
    picked, _ = await _installed(session, PluginInstallStatus.active, **beta)
    other, _ = await _installed(session, PluginInstallStatus.active, **beta)
    await set_beta_communities(session, beta["listing"], picked.id)

    snapshot = (await registration_lookup.load_registrations())[beta["public_id"]]

    assert snapshot.beta_communities == {picked.id}
    assert snapshot.live_in(picked.id)
    assert snapshot.state_in(other.id) is PluginState.suspended

    # One registration speaking for a listing is its plug-in. Two, left by a
    # version that named another service, are told apart by the latest
    # version.
    spoken = "tests.spoken"
    assert await registration_lookup.listing_registration(_RENAMED_LISTING) is None
    await create_plugin_service_registration(
        session, public_id=spoken, listing_uid=_RENAMED_LISTING
    )
    found = await registration_lookup.listing_registration(_RENAMED_LISTING)
    assert found is not None and found.public_id == spoken

    renamed = f"{spoken}-renamed"
    await create_plugin_service_registration(
        session, public_id=renamed, listing_uid=_RENAMED_LISTING
    )
    await create_marketplace_listing(
        session,
        uid=_RENAMED_LISTING,
        public_id=spoken,
        kind="plugin",
        definition={"plugin_kind": "service", "service": {"public_id": renamed}},
    )
    found = await registration_lookup.listing_registration(_RENAMED_LISTING)
    assert found is not None and found.public_id == renamed


async def test_a_suspension_heard_on_the_bus_drops_the_snapshot(session, bus):
    """A suspension, a reach or a beta list written by any process is
    announced on the channel at commit, and hearing it drops the snapshot
    this process holds."""
    await bus.come_up(registration_lookup.CHANNEL)
    for index, moved in enumerate(["suspension", "availability", "beta_list"]):
        public_id, listing = f"{PUBLIC_ID}{index}", f"STATESNAPSHOT{index + 3}"
        await create_plugin_service_registration(
            session, public_id=public_id, listing_uid=listing
        )
        guild, _ = await _installed(
            session,
            PluginInstallStatus.active,
            public_id=public_id,
            listing=listing,
        )
        cached = (await registration_lookup.load_registrations())[public_id]
        assert cached.live_in(guild.id), moved
        if moved == "beta_list":
            await set_beta_communities(session, listing, guild.id)
        else:
            await session.exec(
                update(PluginServiceRegistration)
                .where(PluginServiceRegistration.public_id == public_id)
                .values(
                    suspended_at=datetime.now(UTC) if moved == "suspension" else None,
                    availability=PluginAvailability.beta.value
                    if moved == "availability"
                    else PluginAvailability.none.value,
                )
            )
            await session.commit()
        await bus.hear(registration_lookup.CHANNEL)

        if moved != "beta_list":
            assert (await registration_lookup.load_registrations())[
                public_id
            ] is cached, moved
        await registration_lookup.hint("")
        assert (await registration_lookup.load_registrations())[public_id].live_in(
            guild.id
        ) is (moved == "beta_list"), moved
