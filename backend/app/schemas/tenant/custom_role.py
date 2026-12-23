"""A community's custom roles, as its settings read and write them."""

from typing import Annotated

from pydantic import Field, StringConstraints, field_validator

from app.core.rules import SetBy
from app.models.platform.guild import AdminSurface, CommunityRole
from app.models.tenant.custom_role import (
    CUSTOM_ROLE_NAME_MAX_LENGTH,
    CUSTOM_ROLE_RUNGS,
)
from app.schemas.base import SanitizedBaseModel, TitleStr


class PluginPermissionRef(SanitizedBaseModel):
    """One installed plug-in's community permission."""

    install_id: int
    permission: str = Field(min_length=1, max_length=64)


class CustomRoleRead(SanitizedBaseModel):
    id: int
    name: str
    base_rung: CommunityRole
    """The rung the role applies on: ``member`` or ``admin``."""
    surfaces: list[AdminSurface]
    plugin_permissions: list[PluginPermissionRef] = []
    """The plug-ins' community permissions a role on the admin rung keeps, as
    ``surfaces`` keeps parts of administering the community."""
    set_by: SetBy
    """Who defined the role. The community gives a role the deployment defined, and does
    not change or delete it."""


class CustomRoleCreate(SanitizedBaseModel):
    name: TitleStr = Field(min_length=1, max_length=CUSTOM_ROLE_NAME_MAX_LENGTH)
    base_rung: CommunityRole
    """The rung the role applies on: ``member`` or ``admin``."""
    surfaces: list[AdminSurface] = Field(default_factory=list)
    plugin_permissions: list[PluginPermissionRef] = Field(
        default_factory=list, max_length=1000
    )

    @field_validator("base_rung")
    @classmethod
    def _anchorable(cls, rung: CommunityRole) -> CommunityRole:
        if rung not in CUSTOM_ROLE_RUNGS:
            raise ValueError("a custom role is on the member or the admin rung")
        return rung


class CustomRoleUpdate(SanitizedBaseModel):
    name: TitleStr | None = Field(
        default=None, min_length=1, max_length=CUSTOM_ROLE_NAME_MAX_LENGTH
    )
    surfaces: list[AdminSurface] | None = None
    plugin_permissions: list[PluginPermissionRef] | None = Field(
        default=None, max_length=1000
    )
    """The whole set of plug-ins' community permissions the role keeps."""


class CustomRoleAssignment(SanitizedBaseModel):
    role_id: int | None = None
    """The role to give, or ``null`` to take the person's role off."""


class CustomRoleHolder(SanitizedBaseModel):
    user_id: int
    role_id: int


class HeldSurfacesRead(SanitizedBaseModel):
    surfaces: list[AdminSurface]
    """The parts of administering the community the reader holds."""
    plugin_permissions: list[PluginPermissionRef] = []
    """The installed plug-ins' community permissions they hold, likewise."""


#: A group as a provider spells it, without the spaces around it.
GroupName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class CustomRoleClaimRuleCreate(SanitizedBaseModel):
    provider_id: int
    """One of the community's connected sign-in providers."""
    claim_value: GroupName
    """The group the provider asserts, as the community's other claim rules name it."""
    role_id: int


class CustomRoleClaimRuleUpdate(SanitizedBaseModel):
    """Change the group a rule reads or the role it gives. Its provider and
    its place in the order are not changed here."""

    claim_value: GroupName | None = None
    role_id: int | None = None


class CustomRoleClaimRuleRead(SanitizedBaseModel):
    id: int
    provider_id: int
    claim_value: str
    role_id: int
    position: int
    """Earlier first; the first matching rule decides the role."""


class CustomRoleClaimRuleOrder(SanitizedBaseModel):
    rule_ids: list[int]
    """Every rule's id, once, in the order a sign-in should read them."""
