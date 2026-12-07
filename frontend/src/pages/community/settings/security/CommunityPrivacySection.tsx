/**
 * Community → Security: what leaves the community, and what it keeps about
 * activity.
 *
 * The three notification questions the deployment answers for everybody,
 * asked again of one community, where hiding notification details may cover
 * everything or only the initiatives and community-wide parts it picks;
 * where AI may reach its content: every initiative, the ones it picks, or
 * none; and whether search orders its content by how many members
 * engaged with it lately. Each narrows what the server offers and never widens
 * it, so where the server has already answered, or set the answer for this
 * community, the row shows that answer instead of a switch.
 *
 * The bell inside the app is unaffected, and so is what an account is sent
 * about itself. Each control saves as it is changed.
 */

import { useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  CommunityAuthSettingsRead,
  CommunityAuthSettingsUpdate,
} from "@/api/generated/initiativeAPI.schemas";
import { invalidate, q } from "@/api/query-keys";
import { SettingsRow, SettingsSection } from "@/components/settings/SettingsSection";
import { useUpdateCommunityAuthSettings } from "@/hooks/useCommunityAuthPolicy";
import { useCommunityInitiatives } from "@/hooks/useInitiatives";
import { getErrorMessage } from "@/lib/errorMessage";
import { toast } from "@/lib/mascotToast";
import { Alert, AlertDescription } from "@/ui/alert";
import { Badge } from "@/ui/badge";
import { Checkbox } from "@/ui/checkbox";
import { Label } from "@/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { Switch } from "@/ui/switch";

type PrivacyRule = keyof Pick<
  CommunityAuthSettingsUpdate,
  | "allow_push_notifications"
  | "allow_email_notifications"
  | "redact_notification_content"
  | "allow_ai"
  | "allow_engagement_ranking"
>;

export const CommunityPrivacySection = ({
  communityId,
  communityName,
  settings,
}: {
  communityId: number;
  communityName: string;
  settings: CommunityAuthSettingsRead;
}) => {
  const { t } = useTranslation("settings");
  const update = useUpdateCommunityAuthSettings(communityId);
  const [error, setError] = useState<string | null>(null);

  // What whoever runs the server sets for this community is shown, not offered.
  const fixed = (key: PrivacyRule) => settings.set_by_deployment.includes(key);

  const save = (change: CommunityAuthSettingsUpdate) => {
    setError(null);
    update.mutate(change, {
      onSuccess: () => {
        toast.success(t("communityPrivacy.saved"));
        if ("allow_ai" in change || "allow_ai_initiatives" in change) {
          // The AI buttons read whether AI is on here and whether it reaches
          // each initiative, and turning it off turns the community's
          // connections off.
          void invalidate(q.resolvedAISettings(), q.allInitiatives());
          void invalidate(q.communityAIConnections());
        }
      },
      onError: (err: unknown) => setError(getErrorMessage(err, "settings:communityPrivacy.error")),
    });
  };

  const push = settings.allow_push_notifications && settings.push_allowed_by_platform;
  const email = settings.allow_email_notifications && settings.email_allowed_by_platform;
  const redact = settings.redact_notification_content || settings.redacted_by_platform;
  const ranking =
    settings.allow_engagement_ranking && settings.engagement_ranking_allowed_by_platform;

  // `platform` is the server's answer for every community, which leaves
  // nothing here to decide; it says why in place of the row's own help. A
  // rule said of what the community picks says its own help.
  const rows: {
    key: PrivacyRule;
    label: string;
    on: boolean;
    help?: string;
    platform: string | null;
  }[] = [
    {
      key: "allow_push_notifications",
      label: t("communityPrivacy.push.label"),
      on: push,
      help: push ? t("communityPrivacy.push.onHelp") : t("communityPrivacy.push.offHelp"),
      platform: settings.push_allowed_by_platform ? null : t("communityPrivacy.push.platformHelp"),
    },
    {
      key: "allow_email_notifications",
      label: t("communityPrivacy.email.label"),
      on: email,
      help: email ? t("communityPrivacy.email.onHelp") : t("communityPrivacy.email.offHelp"),
      platform: settings.email_allowed_by_platform
        ? null
        : t("communityPrivacy.email.platformHelp"),
    },
    {
      key: "redact_notification_content",
      label: t("communityPrivacy.redact.label"),
      on: redact,
      platform: settings.redacted_by_platform ? t("communityPrivacy.redact.platformHelp") : null,
    },
    // Shown whether or not the server offers AI features: it also says where
    // personal API keys and AI assistants reach.
    {
      key: "allow_ai",
      label: t("communityPrivacy.ai.label"),
      on: settings.allow_ai || settings.allow_ai_initiatives.length > 0,
      platform: null,
    },
    {
      key: "allow_engagement_ranking",
      label: t("communityPrivacy.ranking.label"),
      on: ranking,
      help: t("communityPrivacy.ranking.help"),
      platform: settings.engagement_ranking_allowed_by_platform
        ? null
        : t("communityPrivacy.ranking.platformHelp"),
    },
  ];

  return (
    <SettingsSection
      title={t("communityPrivacy.title")}
      description={t("communityPrivacy.description", { community: communityName })}
    >
      {rows.map((row) =>
        row.platform !== null || fixed(row.key) ? (
          <SettingsRow
            key={row.key}
            label={row.label}
            value={row.on ? t("settingsSection.on") : t("settingsSection.off")}
            description={row.platform}
            action={<Badge variant="secondary">{t("communityAuth.setByServer")}</Badge>}
          />
        ) : row.key in CHOSEN_RULES ? (
          <ChosenRow
            key={row.key}
            rule={CHOSEN_RULES[row.key as keyof typeof CHOSEN_RULES]}
            settings={settings}
            save={save}
            saving={update.isPending}
          />
        ) : (
          <SettingsRow key={row.key} label={row.label} description={row.help}>
            <Switch
              checked={row.on}
              onCheckedChange={(next) => save({ [row.key]: next } as CommunityAuthSettingsUpdate)}
              disabled={update.isPending}
            />
          </SettingsRow>
        )
      )}
      {error && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
    </SettingsSection>
  );
};

/** How far a rule reaches: nothing, everything, or what the community picks. */
type Reach = "off" | "everything" | "chosen";

/** A rule a community says of everything, of what it picks, or of nothing. */
type ChosenRule = {
  /** The rule for the whole community: on says it of everything. */
  rule: "redact_notification_content" | "allow_ai";
  /** The initiatives it picked. */
  initiatives: "redact_notification_initiatives" | "allow_ai_initiatives";
  /** What it may pick besides its initiatives, worded under
   *  `communityPrivacy.redact`, the one rule that has any. */
  parts: readonly ("redact_community_notices" | "redact_community_plugins")[];
  /** Its words, under `communityPrivacy`. */
  words: "redact" | "ai";
};

const CHOSEN_RULES = {
  redact_notification_content: {
    rule: "redact_notification_content",
    initiatives: "redact_notification_initiatives",
    parts: ["redact_community_notices", "redact_community_plugins"],
    words: "redact",
  },
  allow_ai: { rule: "allow_ai", initiatives: "allow_ai_initiatives", parts: [], words: "ai" },
} as const satisfies Partial<Record<PrivacyRule, ChosenRule>>;

const ChosenRow = ({
  rule,
  settings,
  save,
  saving,
}: {
  rule: ChosenRule;
  settings: CommunityAuthSettingsRead;
  save: (change: CommunityAuthSettingsUpdate) => void;
  saving: boolean;
}) => {
  const { t } = useTranslation("settings");
  // Every initiative in the community, not the seat's own memberships.
  const initiatives = useCommunityInitiatives();
  // Picking "Only what I choose" before ticking anything keeps the list open.
  const [choosing, setChoosing] = useState(false);
  const picked = settings[rule.initiatives];
  const anyPicked = picked.length > 0 || rule.parts.some((part) => settings[part]);
  const mode: Reach = settings[rule.rule] ? "everything" : choosing || anyPicked ? "chosen" : "off";
  const words = `communityPrivacy.${rule.words}` as const;
  const every = (initiatives.data ?? []).map((one) => one.id);
  const parts = (on: boolean) => Object.fromEntries(rule.parts.map((part) => [part, on]));

  const choose = (next: Reach) => {
    setChoosing(next === "chosen");
    if (next === "everything") save({ [rule.rule]: true });
    else if (next === "off") save({ [rule.rule]: false, [rule.initiatives]: [], ...parts(false) });
    // From everything, what it covered stays picked until something is
    // unticked.
    else
      save(
        mode === "everything"
          ? { [rule.rule]: false, [rule.initiatives]: every, ...parts(true) }
          : { [rule.rule]: false }
      );
  };

  const pick = (id: number, on: boolean) =>
    save({
      // Only initiatives still in the community: one deleted since it was
      // picked goes with this save.
      [rule.initiatives]: every.filter((one) => (one === id ? on : picked.includes(one))),
    });

  const options: { value: Reach; label: string }[] = [
    { value: "off", label: t("settingsSection.off") },
    { value: "everything", label: t(`${words}.everything`) },
    { value: "chosen", label: t(`${words}.chosen`) },
  ];

  return (
    <SettingsRow
      label={t(`${words}.label`)}
      description={t(`${words}.${mode}Help`)}
      below={
        mode === "chosen" ? (
          <fieldset className="space-y-2 border-l pl-4" disabled={saving}>
            <legend className="sr-only">{t(`${words}.pick`)}</legend>
            {(initiatives.data ?? []).map((initiative) => (
              <div key={initiative.id} className="flex items-center gap-2">
                <Checkbox
                  id={`${rule.rule}-initiative-${initiative.id}`}
                  checked={picked.includes(initiative.id)}
                  onCheckedChange={(state) => pick(initiative.id, state === true)}
                />
                <Label htmlFor={`${rule.rule}-initiative-${initiative.id}`} className="font-normal">
                  {initiative.name}
                </Label>
              </div>
            ))}
            {rule.parts.map((part) => (
              <div key={part} className="flex items-start gap-2">
                <Checkbox
                  id={`${rule.rule}-${part}`}
                  checked={settings[part]}
                  onCheckedChange={(state) => save({ [part]: state === true })}
                  className="mt-0.5"
                />
                <div className="space-y-0.5">
                  <Label htmlFor={`${rule.rule}-${part}`} className="font-normal">
                    {t(`communityPrivacy.redact.${part}`)}
                  </Label>
                  <p className="text-muted-foreground text-sm">
                    {t(`communityPrivacy.redact.${part}Help`)}
                  </p>
                </div>
              </div>
            ))}
          </fieldset>
        ) : null
      }
    >
      <Select value={mode} onValueChange={(next) => choose(next as Reach)} disabled={saving}>
        <SelectTrigger className="sm:w-52">
          <SelectValue>{options.find((option) => option.value === mode)?.label}</SelectValue>
        </SelectTrigger>
        <SelectContent>
          {options.map((option) => (
            <SelectItem
              key={option.value}
              value={option.value}
              // What to choose from, which leaving everything ticks, is read first.
              disabled={option.value === "chosen" && !initiatives.data}
            >
              {option.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </SettingsRow>
  );
};
