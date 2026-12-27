/**
 * `/settings/properties` — what a tool's items can hold beside their tags: a
 * project's tasks, a calendar's events, a tool plug-in's rows. The tool's
 * properties, made, renamed, reordered and deleted by whoever may change it.
 */

import { InitiativeSettingsPropertiesTab } from "@/components/initiatives/InitiativeSettingsPropertiesTab";

import { useToolSettings } from "./ToolSettingsContext";

export const PropertiesPage = () => {
  const { tool, entity } = useToolSettings();
  return (
    <InitiativeSettingsPropertiesTab
      owner={{ kind: tool, id: entity.id }}
      canManage={entity.can.edit}
    />
  );
};
