/**
 * How community members may enter this initiative.
 *
 * The policy governs only how a membership row comes to exist — never what a
 * member may then see, which stays with initiative membership and per-resource
 * sharing. Three ways in: closed, open to any community member, or open to anyone
 * who asks and a manager lets in.
 *
 * Auto-join — enrolling every future community member on arrival — is a fourth way
 * in, and it lives here because it is not independent of the policy: it is only
 * valid alongside "anyone can join", and the server refuses the other pairs. It
 * is also a community admin's decision rather than a manager's, since it shapes what
 * the whole community's onboarding does, so it is offered only when the caller
 * passes a handler for it.
 *
 * A join form is what somebody answers to join or to ask to join: one of the
 * community's forms. Auto-join asks nothing, so the two are never on together.
 */

import { useTranslation } from "react-i18next";

import { InitiativeJoinPolicy } from "@/api/generated/initiativeAPI.schemas";
import { SettingsRow, SettingsSection } from "@/components/settings/SettingsSection";
import { useCommunityForms } from "@/hooks/useForms";
import { Label } from "@/ui/label";
import { RadioGroup, RadioGroupItem } from "@/ui/radio-group";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { Switch } from "@/ui/switch";

/** Every policy, from the most closed to the most open. */
const SELECTABLE_POLICIES: readonly InitiativeJoinPolicy[] = [
  InitiativeJoinPolicy.private,
  InitiativeJoinPolicy.request,
  InitiativeJoinPolicy.open,
];

export const POLICY_LABEL_KEY: Record<InitiativeJoinPolicy, string> = {
  [InitiativeJoinPolicy.private]: "settings.joinPolicy.privateLabel",
  [InitiativeJoinPolicy.request]: "settings.joinPolicy.requestLabel",
  [InitiativeJoinPolicy.open]: "settings.joinPolicy.openLabel",
};

const POLICY_HELP_KEY: Record<InitiativeJoinPolicy, string> = {
  [InitiativeJoinPolicy.private]: "settings.joinPolicy.privateHelp",
  [InitiativeJoinPolicy.request]: "settings.joinPolicy.requestHelp",
  [InitiativeJoinPolicy.open]: "settings.joinPolicy.openHelp",
};

export interface JoinPolicySectionProps {
  value: InitiativeJoinPolicy;
  onChange: (value: InitiativeJoinPolicy) => void;
  canManage: boolean;
  isSaving: boolean;
  /** "card" (settings, the default) or "plain" for embedding in a form. */
  layout?: "card" | "plain";
  /** Keeps radio ids unique when more than one instance is mounted. */
  idPrefix?: string;
  /** Whether every new community member is enrolled in this initiative on arrival. */
  autoJoin?: boolean;
  /**
   * Change auto-join. Community admins only — omit it for anyone else, who may
   * still set the policy but never this.
   */
  onChangeAutoJoin?: (next: boolean) => void;
  /** The community form joining asks, and how it is changed; omitted where
   *  the section only picks a policy. */
  joinForm?: { value: number | null; onChange: (next: number | null) => void };
}

/** A select's value for no join form. */
const NO_FORM = "none";

/** The community form somebody answers to join or ask to join, or none. */
const JoinFormRow = ({
  value,
  onChange,
  disabled,
  autoJoin,
}: {
  value: number | null;
  onChange: (next: number | null) => void;
  disabled: boolean;
  autoJoin: boolean;
}) => {
  const { t } = useTranslation("initiatives");
  const forms = useCommunityForms().data?.items ?? [];
  // One set by someone who can open a form this reader can't.
  const unknown = value !== null && !forms.some((form) => form.id === value);
  return (
    <div className="border-t pt-4">
      <SettingsRow
        label={t("settings.joinForm.label")}
        description={t("settings.joinForm.help")}
        below={
          autoJoin ? (
            <p className="text-muted-foreground text-sm">{t("settings.joinForm.withAutoJoin")}</p>
          ) : null
        }
      >
        <Select
          value={value === null ? NO_FORM : String(value)}
          onValueChange={(next) => onChange(next === NO_FORM ? null : Number(next))}
          disabled={disabled || autoJoin}
        >
          <SelectTrigger className="w-56">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={NO_FORM}>{t("settings.joinForm.none")}</SelectItem>
            {unknown ? (
              <SelectItem value={String(value)}>{t("settings.joinForm.unreadable")}</SelectItem>
            ) : null}
            {forms.map((form) => (
              <SelectItem key={form.id} value={String(form.id)}>
                {form.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </SettingsRow>
    </div>
  );
};

export const JoinPolicySection = ({
  value,
  onChange,
  canManage,
  isSaving,
  layout = "card",
  idPrefix,
  autoJoin = false,
  onChangeAutoJoin,
  joinForm,
}: JoinPolicySectionProps) => {
  const { t } = useTranslation("initiatives");
  const disabled = !canManage || isSaving;
  const radioId = (policy: InitiativeJoinPolicy) =>
    `${idPrefix ? `${idPrefix}-` : ""}join-policy-${policy}`;

  const canSetAutoJoin = Boolean(onChangeAutoJoin);
  const asksForm = joinForm?.value != null;
  const autoJoinAllowed = value === InitiativeJoinPolicy.open && !asksForm;
  // A manager who cannot turn auto-join off is not offered the policies that
  // would be refused while it is on — the server rejects the pair, so the
  // choice would be a save that could only fail.
  const policyLocked = autoJoin && !canSetAutoJoin;

  const radios = (
    <RadioGroup
      value={value}
      onValueChange={(next) => onChange(next as InitiativeJoinPolicy)}
      disabled={disabled}
      className="gap-3"
      aria-label={t("settings.joinPolicy.title")}
    >
      {SELECTABLE_POLICIES.map((policy) => (
        <div key={policy} className="flex items-start gap-3 rounded-md border px-4 py-3">
          <RadioGroupItem
            id={radioId(policy)}
            value={policy}
            disabled={disabled || (policyLocked && policy !== InitiativeJoinPolicy.open)}
            className="mt-1"
          />
          <div className="min-w-0 space-y-0.5">
            <Label htmlFor={radioId(policy)} className="font-medium">
              {t(POLICY_LABEL_KEY[policy] as never)}
            </Label>
            <p className="text-muted-foreground text-xs">{t(POLICY_HELP_KEY[policy] as never)}</p>
          </div>
        </div>
      ))}
    </RadioGroup>
  );

  if (layout === "plain") {
    return radios;
  }

  const autoJoinBlock = canSetAutoJoin ? (
    <div className="border-t pt-4">
      <SettingsRow
        label={t("settings.autoJoin.label")}
        description={
          value === InitiativeJoinPolicy.open
            ? t("settings.autoJoin.help")
            : t("settings.autoJoin.requiresOpen")
        }
        below={
          asksForm ? (
            <p className="text-muted-foreground text-sm">{t("settings.autoJoin.withForm")}</p>
          ) : autoJoinAllowed ? (
            // The thing everyone assumes and nobody is told: it starts from here.
            <p className="text-muted-foreground text-sm">{t("settings.autoJoin.notRetroactive")}</p>
          ) : null
        }
      >
        <Switch
          checked={autoJoin}
          disabled={disabled || !autoJoinAllowed}
          onCheckedChange={(next) => onChangeAutoJoin?.(next)}
        />
      </SettingsRow>
    </div>
  ) : policyLocked ? (
    <p className="border-t pt-4 text-muted-foreground text-sm">
      {t("settings.autoJoin.lockedNote")}
    </p>
  ) : null;

  return (
    <SettingsSection
      className="mt-4"
      title={t("settings.joinPolicy.title")}
      description={t("settings.joinPolicy.description")}
    >
      {radios}
      {joinForm && value !== InitiativeJoinPolicy.private ? (
        <JoinFormRow
          value={joinForm.value}
          onChange={joinForm.onChange}
          disabled={disabled}
          autoJoin={autoJoin}
        />
      ) : null}
      {autoJoinBlock}
      {canManage ? null : (
        <p className="text-muted-foreground text-sm">{t("settings.editPermissionNote")}</p>
      )}
    </SettingsSection>
  );
};
