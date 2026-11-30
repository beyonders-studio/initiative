"""A listing's terms, and the platform's own meters, as the package signs them.

A package (one of the registry's delivery channels) may sign, under its own
TUF role ``package``, one file per listing it serves:
``entitlements/<listing_uid>.json``::

    {"listing_uid": "...", "access": "open" | "entitled",
     "mandatory": true | false, "meters": {"fire": 1, "write": 1.5, ...}}

* ``access`` — who may install the listing: anyone (``open``), or a community
  holding an active entitlement statement (``entitled``).
* ``mandatory`` — every community has it, whatever the registration says. It
  can add the registration's flag and never clear it.
* ``meters`` — what the plug-in may spend the community's credits on, each
  with its credits per unit.

Only two shapes are valid, and anything else is refused here as the package
build refuses it: ``entitled``, not mandatory, no meters; or ``open`` and
mandatory, which may meter. The file carries nothing else.

Beside them, ``entitlements/platform.json`` holds the meters of the work
Initiative does itself::

    {"meters": {"ai": {"default": {"input": n, "cached_input": n,
                                   "output": n} | null,
                       "models": {"<model id>": {...}}}}}

the platform AI's credits per million input, cached input and output tokens,
for each model by its exact id, with a default for any model it doesn't name.

Every rate is zero or more, with at most one decimal place.

The ``package`` role is delegated by the top-level ``targets`` role over
``entitlements/*`` and ``grants/*``. The public index carries the delegation and
no role file, which reads as "no terms here". Terms are honoured only from a
repository verified under the root shipped in the image, so a deployment
following any other root has no listing with terms and no platform meters.

Pure parsing and the write onto the listings; the client
(:mod:`app.services.marketplace.tuf_registry`) fetches and verifies.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import MarketplaceRegistryMessages as Codes
from app.models.platform.marketplace import (
    ACCESS_ENTITLED,
    ACCESS_OPEN,
    MarketplaceListing,
)
from app.models.platform.publisher import publisher_prefix
from app.models.tenant.credits import METER_PATTERN, PLATFORM_SPENDER
from app.services.marketplace.catalog import REGISTRY_SOURCE
from app.services.marketplace.registry_entries import RegistryError, listing_path

__all__ = [
    "AI_METERS",
    "MAX_PLATFORM_TERMS_BYTES",
    "MAX_TERMS_BYTES",
    "PACKAGE_ROLE",
    "PLATFORM_TERMS",
    "ListingTerms",
    "PlatformTerms",
    "apply_terms",
    "parse_platform_terms",
    "parse_terms",
    "platform_meters",
    "rates",
    "stored_platform_terms",
    "terms_path",
]

#: The delegated role a package signs its terms with.
PACKAGE_ROLE = "package"
#: The directory of the package role's terms files.
TERMS_DIR = "entitlements/"
#: A terms file is a handful of short fields.
MAX_TERMS_BYTES = 4 * 1024
#: The platform's meters rate every model it names.
MAX_PLATFORM_TERMS_BYTES = 64 * 1024
#: The most meters one listing's terms may name.
MAX_METERS = 32
#: The most models the platform's AI meter may name.
MAX_MODELS = 256
#: The name the platform's own meters are signed under.
PLATFORM_TERMS = PLATFORM_SPENDER
#: The units of the platform AI's meter, each rated per million tokens.
AI_METERS = ("input", "cached_input", "output")

_KEYS = frozenset({"listing_uid", "access", "mandatory", "meters"})


@dataclass(frozen=True)
class ListingTerms:
    """What a package says about one listing."""

    access: str
    mandatory: bool
    #: Each meter's credits per unit.
    meters: Mapping[str, Decimal] = field(default_factory=dict)


@dataclass(frozen=True)
class PlatformTerms:
    """The platform AI's credits per million tokens of each kind: for the
    models named, and for any other (``default``, when there is one)."""

    default: Mapping[str, Decimal] | None = None
    models: Mapping[str, Mapping[str, Decimal]] = field(default_factory=dict)

    def for_model(self, model: str) -> Mapping[str, Decimal] | None:
        """The rates for ``model``: its own, the default, or ``None``."""
        return self.models.get(model, self.default)


def terms_path(uid: str) -> str:
    return f"{TERMS_DIR}{uid}.json"


def _invalid(detail: str) -> RegistryError:
    return RegistryError(Codes.TERMS_INVALID, detail)


def _refuse_constant(name: str) -> None:
    raise ValueError(f"{name} is not a number")


def _document(raw: bytes, uid: str) -> dict[str, Any]:
    """The JSON object in ``raw``, its numbers read exactly."""
    try:
        document = json.loads(raw, parse_float=Decimal, parse_constant=_refuse_constant)
    except ValueError as exc:
        raise _invalid(f"{terms_path(uid)} is not JSON") from exc
    if not isinstance(document, dict):
        raise _invalid(f"{terms_path(uid)} is not a JSON object")
    return document


def _rate(value: Any) -> Decimal | None:
    """``value`` as a rate: a number, zero or more, with at most one decimal
    place; ``None`` for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        return None
    rate = Decimal(value)
    if not rate.is_finite() or rate < 0 or (rate * 10) % 1 != 0:
        return None
    return rate


def _rates(
    value: Any, names: Collection[str] | None = None
) -> dict[str, Decimal] | None:
    """``value`` as rates by meter: every key a meter's name (exactly
    ``names``, when given) and every value a rate; ``None`` otherwise."""
    if not isinstance(value, dict) or len(value) > MAX_METERS:
        return None
    if names is not None and set(value) != set(names):
        return None
    out: dict[str, Decimal] = {}
    for meter, raw in value.items():
        rate = _rate(raw)
        if not isinstance(meter, str) or not re.fullmatch(METER_PATTERN, meter):
            return None
        if rate is None:
            return None
        out[meter] = rate
    return out


def rates(stored: Mapping[str, Any]) -> dict[str, Decimal]:
    """Rates as JSON keeps them, read back exactly."""
    return {meter: Decimal(str(rate)) for meter, rate in stored.items()}


def _stored(meters: Mapping[str, Decimal]) -> dict[str, int | float]:
    """Rates as JSON keeps them: a whole rate as an integer."""
    return {
        meter: int(rate) if rate == rate.to_integral_value() else float(rate)
        for meter, rate in meters.items()
    }


def parse_terms(raw: bytes, *, uid: str) -> ListingTerms:
    """The terms in ``raw`` for listing ``uid``. Raises ``RegistryError``."""
    document = _document(raw, uid)
    extra = sorted(set(document) - _KEYS)
    if extra:
        raise _invalid(f"{terms_path(uid)} carries {', '.join(extra)}")
    if document.get("listing_uid") != uid:
        raise _invalid(f"{terms_path(uid)} names another listing")
    access = document.get("access")
    if access not in (ACCESS_OPEN, ACCESS_ENTITLED):
        raise _invalid(f"{terms_path(uid)} has no usable access")
    mandatory = document.get("mandatory")
    if not isinstance(mandatory, bool):
        raise _invalid(f"{terms_path(uid)} has no usable mandatory")
    meters = _rates(document.get("meters", {}))
    if meters is None:
        raise _invalid(f"{terms_path(uid)} has no usable meters")
    if access == ACCESS_ENTITLED and (mandatory or meters):
        raise _invalid(f"{terms_path(uid)}: an entitled listing is never mandatory")
    if access == ACCESS_OPEN and not mandatory:
        raise _invalid(f"{terms_path(uid)}: an open listing with terms is mandatory")
    return ListingTerms(access=access, mandatory=mandatory, meters=meters)


def parse_platform_terms(raw: bytes) -> PlatformTerms:
    """The platform's meters in ``raw``. Raises ``RegistryError``."""
    path = terms_path(PLATFORM_TERMS)
    document = _document(raw, PLATFORM_TERMS)
    meters = document.get("meters")
    ai = meters.get("ai") if isinstance(meters, dict) else None
    if (
        set(document) != {"meters"}
        or not isinstance(meters, dict)
        or set(meters) != {"ai"}
        or not isinstance(ai, dict)
        or set(ai) != {"default", "models"}
    ):
        raise _invalid(f"{path} has no usable meters")
    default = None
    if ai["default"] is not None:
        default = _rates(ai["default"], AI_METERS)
        if default is None:
            raise _invalid(f"{path} has no usable default")
    models = ai["models"]
    if not isinstance(models, dict) or len(models) > MAX_MODELS:
        raise _invalid(f"{path} has no usable models")
    rated: dict[str, dict[str, Decimal]] = {}
    for model, value in models.items():
        model_rates = _rates(value, AI_METERS)
        if not model or model_rates is None:
            raise _invalid(f"{path} has no usable rates for a model")
        rated[model] = model_rates
    return PlatformTerms(default=default, models=rated)


async def apply_terms(
    session: AsyncSession,
    terms: Mapping[str, ListingTerms],
    *,
    keep: Collection[str] | None = (),
    uncertain: Callable[[str], bool] = lambda path: False,
) -> int:
    """Write ``terms`` onto the registry's listings; returns how many changed.

    Every registry listing takes the terms keyed by its uid, or none. A uid in
    ``keep`` keeps what it has, because its terms could not be read this time,
    as does a listing whose publisher's role did not load (``uncertain`` over
    its listing path); ``keep=None`` keeps every listing as it is. Listings
    from any other source are never touched: they hold no terms.
    """
    if keep is None:
        return 0
    listings = (
        await session.exec(
            select(MarketplaceListing).where(
                MarketplaceListing.source == REGISTRY_SOURCE
            )
        )
    ).all()
    changed = 0
    for listing in listings:
        if listing.uid in keep or uncertain(
            listing_path(publisher_prefix(listing.public_id), listing.uid)
        ):
            continue
        stated = terms.get(listing.uid)
        access = stated.access if stated else None
        mandatory = stated.mandatory if stated else False
        meters = _stored(stated.meters) if stated else {}
        if (listing.access, listing.mandatory, dict(listing.meters or {})) == (
            access,
            mandatory,
            meters,
        ):
            continue
        listing.access = access
        listing.mandatory = mandatory
        listing.meters = meters
        session.add(listing)
        changed += 1
    await session.flush()
    return changed


def platform_meters(terms: PlatformTerms | None) -> dict[str, Any] | None:
    """The platform's meters as the status row keeps them."""
    if terms is None:
        return None
    return {
        "ai": {
            "default": _stored(terms.default) if terms.default else None,
            "models": {model: _stored(r) for model, r in terms.models.items()},
        }
    }


def stored_platform_terms(stored: Mapping[str, Any] | None) -> PlatformTerms | None:
    """The platform's meters as the status row keeps them, read back."""
    ai = (stored or {}).get("ai")
    if not isinstance(ai, dict):
        return None
    default = ai.get("default")
    return PlatformTerms(
        default=rates(default) if default else None,
        models={m: rates(r) for m, r in (ai.get("models") or {}).items()},
    )
