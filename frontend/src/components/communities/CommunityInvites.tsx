import { Copy, Trash2 } from "lucide-react";
import { type ReactNode, useMemo, useState } from "react";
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
import type { InviteLinkLimits, NewInvite, useCommunityInvites } from "@/hooks/useCommunityInvites";
import { useServerUrl } from "@/hooks/useCopyLink";
import { useInitiativeRoles } from "@/hooks/useInitiativeRoles";
import { useCommunityInitiatives, useInitiatives } from "@/hooks/useInitiatives";
import { useWizard } from "@/hooks/useWizard";
import { parseEmailList } from "@/lib/emailList";
import { toast } from "@/lib/mascotToast";
import { Button } from "@/ui/button";
import { Combobox } from "@/ui/combobox";
import { DialogFooter } from "@/ui/dialog";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { useRelativeTime } from "@/ui/lib/useRelativeTime";
import { ListSkeleton, SkeletonRegion } from "@/ui/page-skeletons";
import { RadioGroup, RadioGroupItem } from "@/ui/radio-group";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { Textarea } from "@/ui/textarea";
import { WizardBackButton, WizardDialog } from "@/ui/wizard-dialog";

/** The two limits every invite link takes: how many may use it, and for how long. */
export const InviteLimitFields = ({
  idPrefix,
  value,
  onChange,
  singleUse = false,
}: {
  idPrefix: string;
  value: InviteLinkLimits;
  /** Leaves out how many may use it, for an invite that is one person's. */
  singleUse?: boolean;
  onChange: (value: InviteLinkLimits) => void;
}) => {
  const { t } = useTranslation("communities");
  return (
    <>
      {singleUse ? null : (
        <Field label={t("users.maxUsesLabel")}>
          <Input
            type="number"
            min={1}
            value={value.maxUses}
            onChange={(event) => onChange({ ...value, maxUses: Number(event.target.value) })}
          />
        </Field>
      )}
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
const NewInviteLink = ({ code, email }: NewInvite) => {
  const { t } = useTranslation("communities");
  const link = useServerUrl()(`/invite/${encodeURIComponent(code)}`);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(link);
      toast.success(t("users.inviteLinkCopied"));
    } catch (error) {
      console.error(error);
    }
  };
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded border border-primary/40 bg-primary/5 p-4 text-sm">
      <div>
        {email ? <p className="break-all font-medium">{email}</p> : null}
        <p className={email ? "break-all" : "break-all font-medium"}>{link}</p>
        <p className="text-muted-foreground text-xs">{t("users.newInviteLinkOnce")}</p>
      </div>
      <Button variant="outline" size="icon" onClick={() => void copy()}>
        <Copy className="h-4 w-4" />
        <span className="sr-only">
          {email ? t("users.copyInviteLinkFor", { email }) : t("users.copyInviteLink")}
        </span>
      </Button>
    </div>
  );
};

/** The links just made, one for each person an advanced invite named. */
export const NewInviteLinks = ({ invites }: { invites: NewInvite[] }) =>
  invites.map((invite) => <NewInviteLink key={invite.inviteId} {...invite} />);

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

type InviteStep = "who" | "where" | "review";

/**
 * An invite made to order: who may use it, the initiatives it joins with a
 * role in each, and its limits. Each address named gets an invite of its own.
 * Callers mount it only while it is open, so closing it drops the answers; the
 * links it made show where it was opened from.
 */
const AdvancedInviteWizard = ({
  invites,
  nameable,
  fullReach,
  onClose,
}: {
  invites: ReturnType<typeof useCommunityInvites>;
  /** The initiatives the invite may name. */
  nameable: { id: number; name: string }[];
  fullReach: boolean;
  onClose: () => void;
}) => {
  const { t } = useTranslation(["communities", "common"]);
  const { step, go, back, canGoBack } = useWizard<InviteStep>("who");
  const [audience, setAudience] = useState<"anyone" | "emails">("anyone");
  const [emailText, setEmailText] = useState("");
  // What is no address is said once Next is pressed, not while typing.
  const [checked, setChecked] = useState(false);
  const [joins, setJoins] = useState<CommunityInviteGrant[]>([]);
  const [limits, setLimits] = useState<InviteLinkLimits>({ maxUses: 1, expiresDays: 7 });

  const steps: InviteStep[] = nameable.length ? ["who", "where", "review"] : ["who", "review"];
  const { emails, invalid } = useMemo(() => parseEmailList(emailText), [emailText]);
  const byEmail = audience === "emails";
  const initiativeName = (id: number) => nameable.find((row) => row.id === id)?.name ?? "";

  const pickInitiatives = (ids: string[]) =>
    setJoins(
      ids.map(
        (id) =>
          joins.find((join) => join.initiative_id === Number(id)) ?? {
            initiative_id: Number(id),
          }
      )
    );

  const generate = async () => {
    const made = await invites.create(
      byEmail ? { ...limits, maxUses: 1 } : limits,
      { grants: joins },
      byEmail ? emails : undefined
    );
    if (made === (byEmail ? emails.length : 1)) onClose();
    // Trying again makes only the ones still missing.
    else if (byEmail) setEmailText(emails.slice(made).join("\n"));
  };

  /** Back, and the way forward: `onClick`, or the form around it submitted. */
  const footer = (label: string, onClick?: () => void, disabled = false) => (
    <DialogFooter className="flex-row items-center justify-between sm:justify-between">
      {canGoBack ? (
        <WizardBackButton onClick={back} disabled={invites.submitting} label={t("common:back")} />
      ) : (
        <span />
      )}
      <Button
        type={onClick ? "button" : "submit"}
        onClick={onClick}
        disabled={disabled}
        pending={invites.submitting}
      >
        {label}
      </Button>
    </DialogFooter>
  );

  return (
    <WizardDialog
      open
      onOpenChange={(open) => {
        if (!open && !invites.submitting) onClose();
      }}
      className="max-h-full overflow-y-auto"
      title={t("users.advancedInvite")}
      description={t(`users.advanced.${step}`)}
      progress={{ current: steps.indexOf(step) + 1, total: steps.length }}
    >
      {step === "who" ? (
        <div className="space-y-4">
          <RadioGroup
            value={audience}
            onValueChange={(value) => setAudience(value as typeof audience)}
            aria-label={t("users.advanced.who")}
          >
            <div className="flex items-center gap-3">
              <RadioGroupItem value="anyone" id="invite-anyone" />
              <Label htmlFor="invite-anyone">{t("users.advanced.anyone")}</Label>
            </div>
            <div className="flex items-center gap-3">
              <RadioGroupItem value="emails" id="invite-emails" />
              <Label htmlFor="invite-emails">{t("users.advanced.emails")}</Label>
            </div>
          </RadioGroup>
          {byEmail ? (
            <Field
              label={t("users.advanced.emailsLabel")}
              hint={t("users.advanced.emailsHint")}
              error={
                checked && invalid.length
                  ? t("users.advanced.emailsInvalid", { entries: invalid.join(", ") })
                  : undefined
              }
            >
              <Textarea
                value={emailText}
                onChange={(event) => {
                  setEmailText(event.target.value);
                  setChecked(false);
                }}
                rows={4}
              />
            </Field>
          ) : null}
          {footer(
            t("common:next"),
            () => (byEmail && invalid.length ? setChecked(true) : go(steps[1])),
            byEmail && !emails.length && !invalid.length
          )}
        </div>
      ) : null}

      {step === "where" ? (
        <div className="space-y-4">
          <Field label={t("users.joinsLabel")}>
            <div className="space-y-2">
              <Combobox
                multiple
                value={joins.map((join) => String(join.initiative_id))}
                items={nameable.map((row) => ({ value: String(row.id), label: row.name }))}
                onValueChange={pickInitiatives}
                placeholder={t("users.joinsPlaceholder")}
                className="w-full"
              />
              {joins.map((join) => (
                <JoinRoleSelect
                  key={join.initiative_id}
                  initiativeName={initiativeName(join.initiative_id)}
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
          {footer(t("common:next"), () => go("review"))}
        </div>
      ) : null}

      {step === "review" ? (
        // A form, so the number fields hold to their limits.
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            void generate();
          }}
        >
          <div className="space-y-1 text-sm">
            <p className="break-words font-medium">
              {byEmail ? emails.join(", ") : t("users.advanced.anyone")}
            </p>
            {joins.length ? (
              joins.map((join) => (
                <JoinsLine
                  key={join.initiative_id}
                  grant={join}
                  initiativeName={initiativeName(join.initiative_id)}
                />
              ))
            ) : (
              <p className="text-muted-foreground">{t("users.advanced.joinsCommunity")}</p>
            )}
          </div>
          <div className="grid grid-cols-fill-48/3 gap-4">
            <InviteLimitFields
              idPrefix="advanced-invite"
              value={limits}
              onChange={setLimits}
              singleUse={byEmail}
            />
          </div>
          {invites.error ? <p className="text-destructive text-sm">{invites.error}</p> : null}
          {footer(t("users.advanced.generate", { count: byEmail ? emails.length : 1 }))}
        </form>
      ) : null}
    </WizardDialog>
  );
};

/**
 * Inviting members to the active community: a button that makes a link for one
 * person, the wizard for anything more, what stops both at the seat cap, the
 * links just made, and the live ones. Settings › Users shows it, and so does
 * the invite dialog the community's banner and members page open.
 */
export const MemberInvites = ({ invites }: { invites: ReturnType<typeof useCommunityInvites> }) => {
  const { t } = useTranslation("communities");
  const { activeCommunity } = useCommunities();
  const { canSell, openPortal } = useBillingPortal();

  // Seat cap, admin-only on the payload and null when uncapped. A full community
  // mints no invite (the server refuses), so the form says so up front instead
  // of failing on submit. Where a billing portal exists the cap travels with
  // the plan — raising it is an upgrade, not a request to an operator — so the
  // message and its action differ from the self-hosted one.
  const communityId = activeCommunity?.id ?? null;
  const maxUsers = activeCommunity?.max_users ?? null;
  const atUserLimit = maxUsers !== null && (activeCommunity?.member_count ?? 0) >= maxUsers;
  const planName = activeCommunity?.tier_name ?? null;

  // The community the wizard is open in: its initiatives are picked by id,
  // which another community reuses.
  const [advancedIn, setAdvancedIn] = useState<number | null>(null);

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
      <div className="flex flex-wrap items-center gap-2">
        <Button
          onClick={() => void invites.create({ maxUses: 1, expiresDays: 7 })}
          disabled={invites.submitting || atUserLimit}
        >
          {invites.submitting ? t("users.generatingInvite") : t("users.generateInvite")}
        </Button>
        <Button
          variant="outline"
          onClick={() => setAdvancedIn(communityId)}
          disabled={invites.submitting || atUserLimit}
        >
          {t("users.advancedInvite")}
        </Button>
        <p className="text-muted-foreground text-sm">{t("users.generateInviteHint")}</p>
      </div>
      {advancedIn !== null && advancedIn === communityId ? (
        <AdvancedInviteWizard
          invites={invites}
          nameable={nameable}
          fullReach={fullReach}
          onClose={() => setAdvancedIn(null)}
        />
      ) : null}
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
      <NewInviteLinks invites={invites.newInvites} />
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
