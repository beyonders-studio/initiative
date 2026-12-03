import type { FlatNamespace } from "i18next";
import { useTranslation } from "react-i18next";

import type { Tool } from "@/api/generated/initiativeAPI.schemas";
import { ToolPageHeader } from "@/components/tools/ToolPageHeader";
import { useCommunityPlugins } from "@/hooks/useCommunityPlugins";
import { useHeldSurfaces } from "@/hooks/useCustomRoles";
import { communitySurface, toolCamelPlural } from "@/lib/tools";
import { ToolIndexPage } from "@/pages/community/tools/ToolIndexPage";
import type { TranslateFn } from "@/types/i18n";

/**
 * A community plug-in's own page: the community's rows of `tool`, in the same
 * views as an initiative's. They are added by whoever holds the community's
 * job for the tool, once the plug-in is there to hold them.
 */
export function CommunityToolPage({ tool }: { tool: Tool }) {
  const { t: translate } = useTranslation(toolCamelPlural(tool) as FlatNamespace);
  const t = translate as TranslateFn;
  const surface = communitySurface(tool);
  const { holds } = useHeldSurfaces();
  const hasPlugin = Boolean(
    useCommunityPlugins().data?.items.some((plugin) => plugin.tool === tool)
  );

  return (
    <div className="space-y-6">
      <ToolPageHeader tool={tool} initiativeId={null} title={t("community.title")}>
        <p className="text-muted-foreground text-sm">{t("community.description")}</p>
      </ToolPageHeader>
      <ToolIndexPage
        tool={tool}
        fixedInitiativeId={null}
        canCreate={surface !== undefined && holds(surface) && hasPlugin}
      />
    </div>
  );
}
