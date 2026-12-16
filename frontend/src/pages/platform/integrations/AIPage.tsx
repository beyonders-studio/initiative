import { useTranslation } from "react-i18next";

import {
  useGetPlatformAiSettings,
  useListPlatformConnections,
} from "@/api/generated/ai-settings/ai-settings";
import { itemsOf } from "@/api/items";
import {
  AIConnectionManager,
  type ConnectionMutations,
} from "@/components/settings/AIConnectionManager";
import { SettingsRow, SettingsSection } from "@/components/settings/SettingsSection";
import {
  useCreatePlatformConnection,
  useDeletePlatformConnection,
  useFetchPlatformConnectionModels,
  useTestPlatformConnection,
  useUpdatePlatformAISettings,
  useUpdatePlatformConnection,
} from "@/hooks/useAISettings";
import { useAuth } from "@/hooks/useAuth";
import { getProvidersForScope } from "@/lib/ai-providers";
import { toast } from "@/lib/mascotToast";
import { Capability, hasCapability } from "@/lib/permissions";
import { FormSkeleton, SkeletonRegion } from "@/ui/page-skeletons";
import { StatusMessage } from "@/ui/status-message";
import { Switch } from "@/ui/switch";

/**
 * The deployment's AI: one switch, and while it is on, the operator's own
 * connections. Each community's own connections and whether the operator's
 * are offered to it are set per community, in its Manage sheet.
 */
export const AIPage = () => {
  const { t } = useTranslation("settings");
  const { user } = useAuth();
  const isPlatformOwner = hasCapability(user, Capability.configManage);

  const settingsQuery = useGetPlatformAiSettings({ query: { enabled: isPlatformOwner } });
  const enabled = Boolean(settingsQuery.data?.enabled);
  const update = useUpdatePlatformAISettings({
    onSuccess: (result) =>
      toast.success(result.enabled ? t("platformAI.enabledToast") : t("platformAI.disabledToast")),
  });
  const connectionsQuery = useListPlatformConnections({
    query: { enabled: isPlatformOwner && enabled, select: itemsOf },
  });

  const mutations: ConnectionMutations = {
    create: useCreatePlatformConnection(),
    update: useUpdatePlatformConnection(),
    remove: useDeletePlatformConnection(),
    test: useTestPlatformConnection(),
    fetchModels: useFetchPlatformConnectionModels(),
  };

  if (!isPlatformOwner) {
    return <p className="text-muted-foreground text-sm">{t("platformAI.platformOnly")}</p>;
  }

  if (settingsQuery.isLoading) {
    return (
      <SkeletonRegion>
        <FormSkeleton fields={2} />
      </SkeletonRegion>
    );
  }

  if (settingsQuery.isError || !settingsQuery.data) {
    return <StatusMessage onRetry={settingsQuery.refetch} />;
  }

  return (
    <div className="space-y-6">
      <SettingsSection title={t("platformAI.title")} description={t("platformAI.description")}>
        <SettingsRow label={t("platformAI.toggleLabel")} description={t("platformAI.toggleHelp")}>
          <Switch
            checked={enabled}
            disabled={update.isPending}
            onCheckedChange={(checked) => update.mutate({ enabled: Boolean(checked) })}
          />
        </SettingsRow>
      </SettingsSection>

      {enabled && (
        <SettingsSection>
          <AIConnectionManager
            scope="platform"
            connections={connectionsQuery.data ?? []}
            isLoading={connectionsQuery.isLoading}
            isError={connectionsQuery.isError}
            providers={getProvidersForScope("platform")}
            mutations={mutations}
          />
        </SettingsSection>
      )}
    </div>
  );
};
