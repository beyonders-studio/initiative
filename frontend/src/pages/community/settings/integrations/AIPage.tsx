import { useTranslation } from "react-i18next";

import { invalidate, q } from "@/api/query-keys";
import {
  AIConnectionManager,
  type ConnectionMutations,
} from "@/components/settings/AIConnectionManager";
import { SettingsRow, SettingsSection } from "@/components/settings/SettingsSection";
import {
  useCommunityConnections,
  useCreateCommunityConnection,
  useDeleteCommunityConnection,
  useFetchCommunityConnectionModels,
  useTestCommunityConnection,
  useUpdateCommunityConnection,
} from "@/hooks/useAISettings";
import { useCommunities } from "@/hooks/useCommunities";
import {
  useCommunityAuthSettings,
  useUpdateCommunityAuthSettings,
} from "@/hooks/useCommunityAuthPolicy";
import { getProvidersForScope } from "@/lib/ai-providers";
import { getErrorMessage } from "@/lib/errorMessage";
import { toast } from "@/lib/mascotToast";
import { Badge } from "@/ui/badge";
import { FormSkeleton, SkeletonRegion } from "@/ui/page-skeletons";
import { StatusMessage } from "@/ui/status-message";
import { Switch } from "@/ui/switch";

/**
 * The seat's AI surface: whether the community uses the server's AI
 * connections, and its own connections, each while whoever runs the server
 * offers it here. Whether AI may be used here at all is a restriction, on
 * Security.
 */
export const AIPage = () => {
  const { t } = useTranslation("settings");
  const { activeCommunity, activeCommunityReadOnly } = useCommunities();
  // The seat, not admin-or-above: connecting a provider says what leaves
  // the community. The tab is gated the same way; this is the direct-URL half.
  const holdsTheSeat = Boolean(activeCommunity?.can.seat) && !activeCommunityReadOnly;
  const communityId = activeCommunity?.id ?? 0;

  const settingsQuery = useCommunityAuthSettings(communityId, { enabled: holdsTheSeat });
  const settings = settingsQuery.data;
  // Whoever runs the server says which of the two this community has; what it
  // set up while it had them is kept, unused, and not edited here.
  const closed = activeCommunity?.closed_surfaces ?? [];
  const offered = Boolean(settings?.ai_offered_by_platform);
  const showPlatform = offered && !closed.includes("platform_ai");
  const showOwn = offered && !closed.includes("ai_connections");

  const connectionsQuery = useCommunityConnections({ enabled: holdsTheSeat && showOwn });
  // With AI off on Security, no connection can be turned on.
  const aiOff = Boolean(
    settings?.auth_options.includes("restrictions") &&
      !settings.allow_ai &&
      settings.allow_ai_initiatives.length === 0
  );
  const update = useUpdateCommunityAuthSettings(communityId);

  const mutations: ConnectionMutations = {
    create: useCreateCommunityConnection(),
    update: useUpdateCommunityConnection(),
    remove: useDeleteCommunityConnection(),
    test: useTestCommunityConnection(),
    fetchModels: useFetchCommunityConnectionModels(),
  };

  if (!holdsTheSeat) {
    return <p className="text-muted-foreground text-sm">{t("communityAI.adminOnly")}</p>;
  }

  if (settingsQuery.isLoading) {
    return (
      <SkeletonRegion>
        <FormSkeleton fields={2} />
      </SkeletonRegion>
    );
  }

  if (settingsQuery.isError || !settings) {
    return <StatusMessage onRetry={settingsQuery.refetch} />;
  }

  if (!offered) {
    return (
      <SettingsSection title={t("communityAI.title")} description={t("communityAI.notOffered")} />
    );
  }

  const usePlatform = settings.use_platform_ai;
  const setUsePlatform = (next: boolean) =>
    update.mutate(
      { use_platform_ai: next },
      {
        onSuccess: () => {
          toast.success(t("communityAI.platformSaved"));
          // The AI buttons read which connection serves here.
          void invalidate(q.resolvedAISettings());
        },
        onError: (err: unknown) =>
          toast.error(getErrorMessage(err, "settings:communityAI.platformError")),
      }
    );

  return (
    <div className="space-y-6">
      {showPlatform && (
        <SettingsSection title={t("communityAI.title")}>
          {settings.set_by_deployment.includes("use_platform_ai") ? (
            <SettingsRow
              label={t("communityAI.platformLabel")}
              value={usePlatform ? t("settingsSection.on") : t("settingsSection.off")}
              action={<Badge variant="secondary">{t("communityAuth.setByServer")}</Badge>}
            />
          ) : (
            <SettingsRow
              label={t("communityAI.platformLabel")}
              description={
                showOwn ? t("communityAI.platformHelpWithOwn") : t("communityAI.platformHelp")
              }
            >
              <Switch
                checked={usePlatform}
                onCheckedChange={setUsePlatform}
                disabled={update.isPending}
              />
            </SettingsRow>
          )}
        </SettingsSection>
      )}
      {showOwn && (
        <SettingsSection>
          <AIConnectionManager
            scope="community"
            connections={connectionsQuery.data ?? []}
            isLoading={connectionsQuery.isLoading}
            isError={connectionsQuery.isError}
            providers={getProvidersForScope("community")}
            mutations={mutations}
            locked={aiOff}
          />
        </SettingsSection>
      )}
    </div>
  );
};
