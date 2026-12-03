import { useParams } from "@tanstack/react-router";
import { useMemo } from "react";

import { updatePluginToolRow, useReadPluginTool } from "@/api/generated/plugin-tools/plugin-tools";
import { invalidate, q } from "@/api/query-keys";
import { genericFormatOptions } from "@/components/exports/formats";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useCommunityMutation } from "@/hooks/useApiMutation";
import { useCommunityPlugins } from "@/hooks/useCommunityPlugins";
import {
  useDeletePluginToolRow,
  usePluginToolRow,
  useSetPluginToolRowGrants,
} from "@/hooks/usePluginToolRows";
import { useRouteId } from "@/hooks/useRouteId";
import {
  describingField,
  fieldChange,
  fieldValue,
  selectInstalledTools,
  toolOfKind,
} from "@/lib/toolPlugins";

import { ToolSettingsLayout } from "./ToolSettingsLayout";

/**
 * A tool plug-in's own row's settings: every tool's settings frame, over the
 * row as its tool reads it. Its description is the text field its page's
 * header places (`describingField`); its formats are the tool's.
 */
export const ToolPluginSettings = () => {
  const { kind = "" } = useParams({ strict: false }) as { kind?: string };
  const rowId = useRouteId("rowId");
  const installs = useCommunityPlugins({ select: selectInstalledTools });
  const found = installs.data ? toolOfKind(installs.data, kind) : null;
  const query = usePluginToolRow(kind, rowId);
  const formats = useReadPluginTool(useActiveCommunityId(), kind).data?.export_formats;
  // Only the tool's own rows have settings; an item is set where it is.
  const plugin = useMemo(
    () =>
      found && found.table.parent === null
        ? {
            tool: found.tool,
            table: found.table,
            description: describingField(found.table, found.table.layouts.detail.header ?? []),
          }
        : undefined,
    [found]
  );
  const description = plugin?.description ?? null;
  const read = query.data;
  const entity = useMemo(
    () =>
      read && {
        ...read,
        description: description
          ? ((fieldValue(read, description) as string | null) ?? null)
          : null,
      },
    [read, description]
  );
  const update = useCommunityMutation<unknown, { name?: string; description?: string | null }>({
    mutationFn: (communityId, { name, description: said }) =>
      updatePluginToolRow(communityId, kind, rowId ?? 0, {
        ...(name === undefined ? {} : { name }),
        ...(description && said !== undefined ? fieldChange(description, said) : {}),
      }),
    invalidate: () => invalidate(q.pluginToolRows()),
    errorKey: "plugins:error",
  });

  return (
    <ToolSettingsLayout
      tool={kind}
      plugin={plugin}
      entity={plugin ? entity : undefined}
      isLoading={installs.isLoading || query.isLoading}
      isError={rowId === null || query.isError || (installs.isSuccess && !plugin)}
      update={update}
      setGrants={useSetPluginToolRowGrants(kind, rowId ?? 0)}
      remove={useDeletePluginToolRow(kind)}
      exportOptions={formats ? { formats: genericFormatOptions(formats) } : undefined}
    />
  );
};
