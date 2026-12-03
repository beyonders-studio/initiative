"""Tests for reading an IdP's account of an authentication.

Pins the two halves: what a verified id_token's ``amr``/``acr``/``auth_time``
become, and how one provider's entry folds into a session that may already
carry several.
"""

from __future__ import annotations

from app.services.auth.assurance import (
    MAX_AMR_VALUE_LENGTH,
    MAX_AMR_VALUES,
    MAX_AUTH_TIME,
    MAX_CLAIM_VALUES,
    MAX_TRACKED_PROVIDERS,
    POLICY_AMR_MARKERS,
    RESERVED_AMR_PREFIXES,
    SECOND_FACTOR_AMR,
    ProviderAssurance,
    passkey_amr,
    policy_markers,
    read_assurance,
    read_narrowing,
    record_for_provider,
    session_amr,
)


def test_an_idp_that_says_nothing_records_nothing():
    assurance = read_assurance({"sub": "s", "email": "a@example.com"})
    assert assurance == ProviderAssurance()
    assert assurance.as_record() == {}


def test_amr_and_acr_are_read_only_in_the_shapes_oidc_describes():
    for claims in (
        {"amr": "mfa"},
        {"amr": {"0": "mfa"}},
        {"amr": [1, None, True]},
        {"amr": ["", "   "]},
        {"amr": ["x" * (MAX_AMR_VALUE_LENGTH + 1)]},
    ):
        assert read_assurance(claims).amr == (), claims

    claims = {"amr": [" pwd ", "pwd", *[f"m{i}" for i in range(MAX_AMR_VALUES + 5)]]}
    amr = read_assurance(claims).amr
    assert amr[0] == "pwd"
    assert len(amr) == MAX_AMR_VALUES
    assert len(set(amr)) == len(amr)

    for value in (123, ["phr"], "", "  ", "x" * 300):
        assert read_assurance({"acr": value}).acr is None, value


def test_auth_time_is_read_as_epoch_seconds_or_not_at_all():
    for value, expected in (
        (1757600000, 1757600000),
        (1757600000.0, 1757600000),
        ("1757600000", 1757600000),
        (True, None),
        (0, None),
        (-5, None),
        ("yesterday", None),
        (None, None),
        (1757600000.5, None),
        (MAX_AUTH_TIME, MAX_AUTH_TIME),
        (MAX_AUTH_TIME + 1, None),
        (str(MAX_AUTH_TIME), MAX_AUTH_TIME),
        # Values past MAX_AUTH_TIME, in each shape a JSON number arrives in.
        ("9" * 5000, None),
        (10**40, None),
        (1e300, None),
        (float("inf"), None),
        (float("nan"), None),
    ):
        got = read_assurance({"auth_time": value}).auth_time
        assert got == expected, (str(value)[:20], got)


def test_a_provider_replaces_only_its_own_entry_in_a_bounded_record():
    merged = record_for_provider(
        {
            "4": {"auth_time": 100, "amr": ["pwd"]},
            "9": {"auth_time": 200, "amr": ["mfa"]},
        },
        provider_id=4,
        assurance=ProviderAssurance(auth_time=300, amr=("mfa", "hwk")),
    )
    assert merged == {
        "4": {"auth_time": 300, "amr": ["mfa", "hwk"]},
        "9": {"auth_time": 200, "amr": ["mfa"]},
    }

    assert record_for_provider(
        None, provider_id=7, assurance=ProviderAssurance(auth_time=1)
    ) == {"7": {"auth_time": 1}}

    # An entry that is not an object is not carried forward.
    merged = record_for_provider(
        {"4": "pwd", "9": {"auth_time": 2}},
        provider_id=1,
        assurance=ProviderAssurance(auth_time=3),
    )
    assert merged == {"1": {"auth_time": 3}, "9": {"auth_time": 2}}

    # A provider that now says nothing leaves no entry.
    merged = record_for_provider(
        {"4": {"auth_time": 100, "amr": ["mfa"]}, "9": {"auth_time": 2}},
        provider_id=4,
        assurance=ProviderAssurance(),
    )
    assert merged == {"9": {"auth_time": 2}}

    # The least recently authenticated fall off first, never the provider
    # just used.
    prior = {
        str(pid): {"auth_time": pid} for pid in range(1, MAX_TRACKED_PROVIDERS + 5)
    }
    merged = record_for_provider(
        prior, provider_id=999, assurance=ProviderAssurance(auth_time=1)
    )
    assert len(merged) == MAX_TRACKED_PROVIDERS
    assert "999" in merged
    assert "1" not in merged
    assert str(MAX_TRACKED_PROVIDERS + 4) in merged


def test_the_session_amr_names_the_provider_and_counts_a_factor_only_when_told():
    """The session amr holds the provider's marker and its values; the second
    factor marker is added only with ``asserts_second_factor``."""
    assurance = read_assurance({"amr": ["mfa", "pwd"]})
    assert session_amr("acme", assurance, asserts_second_factor=True) == [
        "mfa",
        "oidc:acme",
        "pwd",
    ]
    assert session_amr("google", ProviderAssurance(amr=["pwd"])) == [
        "oidc:google",
        "pwd",
    ]
    assert set(
        session_amr(
            "corp", ProviderAssurance(amr=["mfa", "hwk"]), asserts_second_factor=True
        )
    ) == {"oidc:corp", "mfa", "hwk"}
    assert set(session_amr("corp", ProviderAssurance(amr=["mfa", "hwk", "pwd"]))) == {
        "oidc:corp",
        "pwd",
    }

    # Pocket ID names a passkey sign-in ``phr`` rather than ``mfa``.
    for assurance in (
        ProviderAssurance(amr=("phr",)),
        ProviderAssurance(amr=("phrh",)),
        ProviderAssurance(acr="phr"),
    ):
        assert SECOND_FACTOR_AMR in session_amr(
            "pocket-id", assurance, asserts_second_factor=True
        ), assurance
        assert SECOND_FACTOR_AMR not in session_amr("pocket-id", assurance), assurance

    # An emailed one-time code alone is one factor.
    assert session_amr(
        "pocket-id", ProviderAssurance(amr=("otp",)), asserts_second_factor=True
    ) == ["oidc:pocket-id", "otp"]

    # Values outside the rule's vocabulary are kept either way.
    silent = session_amr("corp", ProviderAssurance(amr=["pwd", "kba"]))
    counted = session_amr(
        "corp", ProviderAssurance(amr=["pwd", "kba"]), asserts_second_factor=True
    )
    assert silent == counted == ["kba", "oidc:corp", "pwd"]


def test_only_the_claims_somebody_narrows_by_are_recorded():
    """Named claims are kept in the record; an absent claim records no key,
    and a list keeps at most MAX_CLAIM_VALUES values."""
    narrowing = read_narrowing({"hd": "acme.com"}, None, ["hd"])
    assert ProviderAssurance(auth_time=1, claims=narrowing).as_record() == {
        "auth_time": 1,
        "claims": {"hd": ["acme.com"]},
    }

    claims = {"hd": "acme.com", "groups": ["eng"], "email": "a@acme.com"}
    assert read_narrowing(claims, None, ["hd"]) == (("hd", ("acme.com",)),)
    assert read_narrowing(claims, None, []) == ()

    assert read_narrowing({"sub": "x"}, None, ["hd"]) == ()
    assert ProviderAssurance(claims=()).as_record() == {}

    # The same dot-path extractor the group rules use.
    assert read_narrowing(
        {"realm_access": {"roles": ["eng"]}}, None, ["realm_access.roles"]
    ) == (("realm_access.roles", ("eng",)),)

    claims = {"groups": [f"team-{n}" for n in range(200)]}
    ((_, values),) = read_narrowing(claims, None, ["groups"])
    assert len(values) == MAX_CLAIM_VALUES


def test_a_provider_does_not_write_our_markers():
    """A provider amr value starting with a reserved prefix is dropped, and
    stays dropped in the session amr."""
    for sent, kept in (
        (["guild:99", "oidc:elsewhere", "mfa"], ("mfa",)),
        # Values are trimmed first.
        (["  guild:99  "], ()),
        # Only a value starting with the prefix is dropped.
        (["not-guild:99"], ("not-guild:99",)),
        *[([f"{prefix}anything"], ()) for prefix in RESERVED_AMR_PREFIXES],
    ):
        got = read_assurance({"amr": sent}).amr
        assert got == kept, (sent, got)

    amr = session_amr("corp", read_assurance({"amr": ["guild:99", "pwd"]}))
    assert "guild:99" not in amr
    assert set(amr) == {"oidc:corp", "pwd"}


def test_only_this_modules_own_markers_reach_a_rule():
    """``policy_markers`` keeps only values in POLICY_AMR_MARKERS, which holds
    both markers a passkey writes."""
    assert policy_markers(["pwd", "mfa", "hwk", "oidc:corp", "otp"]) == frozenset(
        {"mfa", "hwk"}
    )
    assert policy_markers(None) == frozenset()
    assert policy_markers([]) == frozenset()
    assert policy_markers(["mfa,hwk"]) == frozenset()
    assert policy_markers(["hwk,"]) == frozenset()

    for marker in POLICY_AMR_MARKERS:
        assert policy_markers([marker]) == frozenset({marker}), marker
    for backed_up in (True, False):
        assert policy_markers(passkey_amr(backed_up=backed_up)) == frozenset(
            passkey_amr(backed_up=backed_up)
        ), backed_up
