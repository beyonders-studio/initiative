import { Copy, Trash2 } from "lucide-react";
import { type FormEvent, type ReactNode, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type CommunityInviteGrant,
  type CommunityInviteRead,
  type InitiativeRoleRead,
  SupportTopic,
} from "@/api/generated/initiativeAPI.schemas";
import { HelpLink } from "@/components/support/HelpLink";
import { useBillingPortal } from "@/hooks/useBillingPortal";
import { useCommunities } from "@/hooks/useCommunities";
import type { InviteLinkLimits, useCommunityInvites } from "@/hooks/useCommunityInvites";
import { useInitiativeRoles } from "@/hooks/useInitiativeRoles";
import { useCommunityInitiatives, useInitiatives } from "@/hooks/useInitiatives";
import { toast } from "@/lib/mascotToast";
import { Button } from "@/ui/button";
import { Combobox } from "@/ui/combobox";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { useRelativeTime } from "@/ui/lib/useRelativeTime";
import { ListSkeleton, SkeletonRegion } from "@/ui/page-skeletons";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

const inviteLinkForCode = (code: string) => {
  const base = import.meta.env.VITE_APP_URL?.trim() || window.location.origin;
  const normalizedBase = base.endsWith("/") ? base.slice(0, -1) : base;
  return `${normalizedBase}/invite/${encodeURIComponent(code)}`;
};

/** The two limits every invite link takes: how many may use it, and for how long. */
export const InviteLimitFields = ({
  idPrefix,
  value,
  onChange,
}: {
  idPrefix: string;
  value: InviteLinkLimits;
  onChange: (value: InviteLinkLimits) => void;
}) => {
  const { t } = useTranslation("communities");
  return (
    <>
      <Field label={t("users.maxUsesLabel")}>
        <Input
          type="number"
          min={1}
          value={value.maxUses}
          onChange={(event) => onChange({ ...value, maxUses: Number(event.target.value) })}
        />
      </Field>
      <Field label={t("users.expiresDaysLabel")}>
        <Input
          type="number"
          min={0}
          value={value.expiresDays}
          onChange={(event) => onChange({ ...value, expiresDays: Number(event.target.value) })}
        />
      </Field>
    </>
  );
};

/** The link of an invite just made, with a copy button. Its code is shown this once. */
export const NewInviteLink = ({ code }: { code: string }) => {
  const { t } = useTranslation("communities");
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(inviteLinkForCode(code));
      toast.success(t("users.inviteLinkCopied"));
    } catch (error) {
      console.error(error);
    }
  };
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded border border-primary/40 bg-primary/5 p-4 text-sm">
      <div>
        <p className="break-all font-medium">{inviteLinkForCode(code)}</p>
        <p className="text-muted-foreground text-xs">{t("users.newInviteLinkOnce")}</p>
      </div>
      <Button variant="outline" size="icon" onClick={() => void copy()}>
        <Copy className="h-4 w-4" />
        <span className="sr-only">{t("users.copyInviteLink")}</span>
      </Button>
    </div>
  );
};

/**
 * Live "N uses · expires M" line for one invite. A component (not an inline
 * hook) so `useRelativeTime` can run per invite inside the invites map.
 */
const InviteUsesLine = ({ invite }: { invite: CommunityInviteRead }) => {
  const { t } = useTranslation("communities");
  const relativeExpiry = useRelativeTime(invite.expires_at);
  const expires = invite.expires_at != null ? relativeExpiry : t("users.neverExpires");
  return (
    <p className="text-muted-foreground">
      {t("users.usesFormat", { uses: invite.uses, max: invite.max_uses ?? "∞", expires })}
    </p>
  );
};

/** A community's invites, each with how it has been used and a delete button. */
export const CommunityInviteList = ({
  invites,
  isLoading,
  error,
  emptyText,
  onDelete,
  detail,
}: {
  invites: CommunityInviteRead[];
  isLoading: boolean;
  error: string | null;
  emptyText: string;
  onDelete: (inviteId: number) => void;
  /** More about one invite, under its uses. */
  detail?: (invite: CommunityInviteRead) => ReactNode;
}) => {
  const { t } = useTranslation("communities");
  return (
    <>
      {isLoading ? (
        <SkeletonRegion>
          <ListSkeleton rows={2} avatar={false} />
        </SkeletonRegion>
      ) : null}
      {error ? <p className="text-destructive text-sm">{error}</p> : null}
      {!isLoading && !invites.length ? (
        <p className="text-muted-foreground text-sm">{emptyText}</p>
      ) : null}
      <div className="space-y-3">
        {invites.map((invite) => (
          <div
            key={invite.id}
            className="flex flex-wrap items-center justify-between gap-3 rounded border bg-muted/30 p-4 text-sm"
          >
            <div>
              <p className="font-medium">{invite.invitee_email ?? t("users.inviteLinkTitle")}</p>
              <InviteUsesLine invite={invite} />
              {detail?.(invite)}
            </div>
            <Button variant="outline" size="icon" onClick={() => onDelete(invite.id)}>
              <Trash2 className="h-4 w-4" />
              <span className="sr-only">{t("users.deleteInviteLink")}</span>
            </Button>
          </div>
        ))}
      </div>
    </>
  );
};

/** The role somebody joins an initiative with when an invite names none. */
const memberRole = (roles: InitiativeRoleRead[]) =>
  roles.find((role) => role.is_builtin && role.name === "member");

/** One initiative a member invite names, and the role picked for it. */
const JoinRoleSelect = ({
  initiativeName,
  join,
  fullReach,
  onChange,
}: {
  initiativeName: string;
  join: CommunityInviteGrant;
  /** A role with Full access is the community admin's to give. */
  fullReach: boolean;
  onChange: (roleId: number | null) => void;
}) => {
  const { t } = useTranslation("communities");
  const roles = (useInitiativeRoles(join.initiative_id).data ?? []).filter(
    (role) => fullReach || !role.override_share_restrictions
  );
  const fallback = memberRole(roles);
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded border px-3 py-2 text-sm">
      <p className="font-medium">{initiativeName}</p>
      <Select
        value={String(join.role_id ?? fallback?.id ?? "")}
        onValueChange={(next) => onChange(Number(next) === fallback?.id ? null : Number(next))}
      >
        <SelectTrigger
          className="w-48"
          aria-label={t("users.joinRole", { initiative: initiativeName })}
        >
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {roles.map((role) => (
            <SelectItem key={role.id} value={String(role.id)}>
              {role.display_name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
};

/** "Joins Front desk as Member": where one member invite leads. */
const JoinsLine = ({
  grant,
  initiativeName,
}: {
  grant: CommunityInviteGrant;
  initiativeName: string;
}) => {
  const { t } = useTranslation("communities");
  const roles = useInitiativeRoles(grant.initiative_id).data ?? [];
  const role =
    grant.role_id == null
      ? memberRole(roles)
      : roles.find((candidate) => candidate.id === grant.role_id);
  return (
    <p className="text-muted-foreground">
      {t("users.joinsAs", { initiative: initiativeName, role: role?.display_name ?? "" })}
    </p>
  );
};

/**
 * Inviting members to the active community: the form that makes a link, the
 * initiatives it joins, what stops it at the seat cap, the link just made, and
 * the live ones. Settings › Users shows it, and so does the invite dialog the
 * community's banner and members page open.
 */
export const MemberInvites = ({ invites }: { invites: ReturnType<typeof useCommunityInvites> }) => {
  const { t } = useTranslation("communities");
  const { activeCommunity } = useCommunities();
  const { canSell, openPortal } = useBillingPortal();
  const [limits, setLimits] = useState<InviteLinkLimits>({ maxUses: 1, expiresDays: 7 });
  const [joins, setJoins] = useState<CommunityInviteGrant[]>([]);

  // Seat cap, admin-only on the payload and null when uncapped. A full community
  // mints no invite (the server refuses), so the form says so up front instead
  // of failing on submit. Where a billing portal exists the cap travels with
  // the plan — raising it is an upgrade, not a request to an operator — so the
  // message and its action differ from the self-hosted one.
  const communityId = activeCommunity?.id ?? null;
  const maxUsers = activeCommunity?.max_users ?? null;
  const atUserLimit = maxUsers !== null && (activeCommunity?.member_count ?? 0) >= maxUsers;
  const planName = activeCommunity?.tier_name ?? null;

  // Initiatives are picked by id, which another community reuses.
  const [joinsFor, setJoinsFor] = useState(communityId);
  if (joinsFor !== communityId) {
    setJoinsFor(communityId);
    setJoins([]);
  }

  // An invite may name any initiative the community's admin may, and only the
  // ones somebody else manages.
  const fullReach = Boolean(activeCommunity?.can.administer);
  const everyInitiative = useCommunityInitiatives({ enabled: fullReach });
  const ownInitiatives = useInitiatives({ enabled: !fullReach });
  const nameable = useMemo(
    () =>
      ((fullReach ? everyInitiative.data : ownInitiatives.data) ?? []).filter(
        (row) => row.archived_at == null && (fullReach || row.can.manage)
      ),
    [fullReach, everyInitiative.data, ownInitiatives.data]
  );
  const initiativeNames = useMemo(
    () => new Map(nameable.map((row) => [row.id, row.name])),
    [nameable]
  );

  const create = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!atUserLimit) void invites.create(limits, { grants: joins });
  };

  const pickInitiatives = (ids: string[]) =>
    setJoins(
      ids.map(
        (id) =>
          joins.find((join) => join.initiative_id === Number(id)) ?? {
            initiative_id: Number(id),
          }
      )
    );

  /** Where one member invite leads, for the initiatives the reader may see. */
  const invitesJoins = (invite: CommunityInviteRead) =>
    invite.grants
      .filter((grant) => grant.resource_type == null && initiativeNames.has(grant.initiative_id))
      .map((grant) => (
        <JoinsLine
          key={grant.initiative_id}
          grant={grant}
          initiativeName={initiativeNames.get(grant.initiative_id) ?? ""}
        />
      ));

  return (
    <div className="space-y-4">
      <form className="space-y-4" onSubmit={create}>
        <div className="grid grid-cols-fill-48/3 gap-4">
          <InviteLimitFields idPrefix="invite" value={limits} onChange={setLimits} />
        </div>
        {nameable.length ? (
          <Field label={t("users.joinsLabel")}>
            <div className="space-y-2">
              <Combobox
                multiple
                value={joins.map((join) => String(join.initiative_id))}
                items={nameable.map((row) => ({ value: String(row.id), label: row.name }))}
                onValueChange={pickInitiatives}
                placeholder={t("users.joinsPlaceholder")}
                className="w-full max-w-72"
              />
              {joins.map((join) => (
                <JoinRoleSelect
                  key={join.initiative_id}
                  initiativeName={initiativeNames.get(join.initiative_id) ?? ""}
                  join={join}
                  fullReach={fullReach}
                  onChange={(roleId) =>
                    setJoins(
                      joins.map((each) =>
                        each.initiative_id === join.initiative_id
                          ? { ...each, role_id: roleId }
                          : each
                      )
                    )
                  }
                />
              ))}
            </div>
          </Field>
        ) : null}
        <Button type="submit" disabled={invites.submitting || atUserLimit}>
          {invites.submitting ? t("users.generatingInvite") : t("users.generateInvite")}
        </Button>
      </form>
      {atUserLimit && canSell && communityId && activeCommunity?.can.seat ? (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-muted-foreground text-sm">
            {planName
              ? t("users.inviteSeatsFullPlan", { plan: planName, count: maxUsers ?? 0 })
              : t("users.inviteSeatsFullUpgrade", { count: maxUsers ?? 0 })}
          </p>
          <Button size="sm" onClick={() => void openPortal(communityId, "upgrade")}>
            {t("usagePanel.upgrade")}
          </Button>
        </div>
      ) : atUserLimit ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <p className="text-muted-foreground text-sm">
            {t("users.inviteSeatsFull", { max: maxUsers })}
          </p>
          <HelpLink topic={SupportTopic.community} communityId={communityId} />
        </div>
      ) : null}
      {invites.newInviteCode ? <NewInviteLink code={invites.newInviteCode} /> : null}
      <div className="h-px bg-border" />
      {/* Guest invites are Settings › Guests'; these are for members. */}
      <CommunityInviteList
        invites={invites.invites.filter((invite) => invite.guest_days == null)}
        isLoading={invites.isLoading}
        error={invites.error}
        emptyText={t("users.noActiveInvites")}
        onDelete={(inviteId) => void invites.remove(inviteId)}
        detail={invitesJoins}
      />
    </div>
  );
};
