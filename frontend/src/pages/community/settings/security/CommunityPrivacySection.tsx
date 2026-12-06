/**
 * Community → Security: what leaves the community, and what it keeps about
 * activity.
 *
 * The three notification questions the deployment answers for everybody,
 * asked again of one community, where hiding notification details may cover
 * everything or only the initiatives and community-wide parts it picks;
 * whether AI features may send its content to a
 * provider at all; and whether search orders its content by how many members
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
        if ("allow_ai" in change) {
          // The AI buttons read whether AI is on here, and turning it off
          // turns the community's connections off.
          void invalidate(q.resolvedAISettings());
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
  // nothing here to decide; it says why in place of the row's own help.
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
    ...(settings.ai_offered_by_platform
      ? [
          {
            key: "allow_ai" as const,
            label: t("communityPrivacy.ai.label"),
            on: settings.allow_ai,
            help: t("communityPrivacy.ai.help"),
            platform: null,
          },
        ]
      : []),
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
        ) : row.key === "redact_notification_content" ? (
          <RedactionRow key={row.key} settings={settings} save={save} saving={update.isPending} />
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

/** What a community hides of its notifications: nothing, everything, or what
 *  it picks. */
type Redaction = "off" | "everything" | "chosen";

/** The parts a community may pick besides its initiatives. */
const COMMUNITY_PARTS = ["redact_community_notices", "redact_community_plugins"] as const;

const RedactionRow = ({
  settings,
  save,
  saving,
}: {
  settings: CommunityAuthSettingsRead;
  save: (change: CommunityAuthSettingsUpdate) => void;
  saving: boolean;
}) => {
  const { t } = useTranslation("settings");
  // Every initiative in the community, not the seat's own memberships.
  const initiatives = useCommunityInitiatives();
  // Picking "Only what I choose" before ticking anything keeps the list open.
  const [choosing, setChoosing] = useState(false);
  const picked = settings.redact_notification_initiatives;
  const anyPicked = picked.length > 0 || COMMUNITY_PARTS.some((part) => settings[part]);
  const mode: Redaction = settings.redact_notification_content
    ? "everything"
    : choosing || anyPicked
      ? "chosen"
      : "off";

  const choose = (next: Redaction) => {
    setChoosing(next === "chosen");
    if (next === "everything") save({ redact_notification_content: true });
    else if (next === "chosen") save({ redact_notification_content: false });
    else
      save({
        redact_notification_content: false,
        redact_notification_initiatives: [],
        redact_community_notices: false,
        redact_community_plugins: false,
      });
  };

  const pick = (id: number, on: boolean) =>
    save({
      // Only initiatives still in the community: one deleted since it was
      // picked goes with this save.
      redact_notification_initiatives: (initiatives.data ?? [])
        .map((one) => one.id)
        .filter((one) => (one === id ? on : picked.includes(one))),
    });

  const options: { value: Redaction; label: string }[] = [
    { value: "off", label: t("settingsSection.off") },
    { value: "everything", label: t("communityPrivacy.redact.everything") },
    { value: "chosen", label: t("communityPrivacy.redact.chosen") },
  ];

  return (
    <SettingsRow
      label={t("communityPrivacy.redact.label")}
      description={t(`communityPrivacy.redact.${mode}Help`)}
      below={
        mode === "chosen" ? (
          <fieldset className="space-y-2 border-l pl-4" disabled={saving}>
            <legend className="sr-only">{t("communityPrivacy.redact.pick")}</legend>
            {(initiatives.data ?? []).map((initiative) => (
              <div key={initiative.id} className="flex items-center gap-2">
                <Checkbox
                  id={`redact-initiative-${initiative.id}`}
                  checked={picked.includes(initiative.id)}
                  onCheckedChange={(state) => pick(initiative.id, state === true)}
                />
                <Label htmlFor={`redact-initiative-${initiative.id}`} className="font-normal">
                  {initiative.name}
                </Label>
              </div>
            ))}
            {COMMUNITY_PARTS.map((part) => (
              <div key={part} className="flex items-start gap-2">
                <Checkbox
                  id={`redact-${part}`}
                  checked={settings[part]}
                  onCheckedChange={(state) =>
                    save({ [part]: state === true } as CommunityAuthSettingsUpdate)
                  }
                  className="mt-0.5"
                />
                <div className="space-y-0.5">
                  <Label htmlFor={`redact-${part}`} className="font-normal">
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
      <Select value={mode} onValueChange={(next) => choose(next as Redaction)} disabled={saving}>
        <SelectTrigger className="sm:w-52">
          <SelectValue>{options.find((option) => option.value === mode)?.label}</SelectValue>
        </SelectTrigger>
        <SelectContent>
          {options.map((option) => (
            <SelectItem key={option.value} value={option.value}>
              {option.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </SettingsRow>
  );
};
