/**
 * `/settings/layouts` — how a tool lays out what it holds: each of its
 * layouts, when it was last changed, and, for a project, which views it shows
 * and the one it opens on, with the way into the layout editor.
 *
 * Changing them is a step above write access (the tool's owner, the
 * initiative's managers, or a community admin). The server decides, and says
 * so on the set. The tab bar offers this section only then, and the section
 * refuses anyone else on its own too, since the address is typeable.
 *
 * A tool plug-in's row lays out the items under it, so its layouts are its
 * item table's there, opened in that table's editor.
 */

import { FileText } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Tool } from "@/api/generated/initiativeAPI.schemas";
import { SettingsPermissionRequired } from "@/components/settings/SettingsPermissionRequired";
import { detailLayoutLooks } from "@/components/tools/projects/projectTasksConfig";
import { TaskTypeDeleteDialog } from "@/components/tools/projects/TaskTypeDeleteDialog";
import { instanceTarget, useSaveLayouts, useToolLayouts } from "@/hooks/useToolLayouts";
import { useCommunityPath } from "@/lib/communityUrl";
import { toolLayoutTarget, toolPluginLayoutsRoute, toolText } from "@/lib/toolPlugins";
import { toolDetailRoute } from "@/lib/tools";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/ui/card";
import { LayoutsOverview } from "@/ui/layouts/LayoutList";

import { useToolSettings } from "./ToolSettingsContext";

export const LayoutsPage = () => {
  const { tool, plugin, entity } = useToolSettings();
  const { t, i18n } = useTranslation(["layouts", "plugins"]);
  const gp = useCommunityPath();
  const items = plugin ? plugin.tool.tables.get(plugin.table.items[0] ?? "") : undefined;
  const initiativeId = entity.initiative_id ?? 0;
  const target = items
    ? toolLayoutTarget(items.kind, initiativeId, entity.id)
    : instanceTarget(tool, entity.id);
  const set = useToolLayouts(plugin && !items ? null : target).data;
  const save = useSaveLayouts(target);

  if (!set) return null;
  if (!set.can_configure) return <SettingsPermissionRequired scope="tool" />;

  const editor = gp(
    items
      ? toolPluginLayoutsRoute(initiativeId, items.kind, entity.id)
      : `${toolDetailRoute(tool as Tool, entity.initiative_id, entity.id)}/layouts`
  );
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t("tab")}</CardTitle>
        <CardDescription>{t("settingsDescription")}</CardDescription>
      </CardHeader>
      <CardContent>
        <LayoutsOverview
          layouts={set.layouts}
          pageLooks={
            items
              ? {
                  [items.kind]: {
                    icon: FileText,
                    labelKey: "",
                    label: t("plugins:tool.layout.name", {
                      name: toolText(items.name, i18n.language),
                    }),
                  },
                }
              : detailLayoutLooks
          }
          save={save.mutateAsync}
          typeDelete={
            tool === Tool.project
              ? (typeId, onClose) => (
                  <TaskTypeDeleteDialog projectId={entity.id} typeId={typeId} onClose={onClose} />
                )
              : undefined
          }
          editor={editor}
        />
      </CardContent>
    </Card>
  );
};
