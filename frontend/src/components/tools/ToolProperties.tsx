/**
 * A tool's own properties, under its name: facts about this one tool, which no
 * other tool shares (what several things share is a tag). Whoever may edit the
 * tool adds one from here and fills it in; a reader sees the ones it holds. A
 * tool in no initiative has none.
 */
import { useMemo } from "react";

import type { ContentKind, PropertySummary, ToolCan } from "@/api/generated/initiativeAPI.schemas";
import { type FieldSaveKind, itemSaves } from "@/hooks/useFieldSave";
import { propertySaves } from "@/hooks/useProperties";
import { usePropertyEnv } from "@/hooks/usePropertyEnv";
import { PropertiesField } from "@/ui/layouts/fieldEditors";

export interface ToolPropertiesEntity {
  id: number;
  initiative_id: number | null;
  archived_at?: string | null;
  properties?: PropertySummary[];
  updated_at?: string;
  can: Pick<ToolCan, "edit">;
}

export interface ToolPropertiesProps {
  /** A built-in tool, or a tool plug-in's kind. */
  tool: string;
  entity: ToolPropertiesEntity;
  /** How a tool plug-in's row is saved; a built-in tool's are its kind's. */
  saves?: FieldSaveKind<{ properties: PropertySummary[] }, never>;
  /** Drawn as content, for someone viewing what they may edit. */
  readOnly?: boolean;
}

export const ToolProperties = ({ tool, entity, saves, readOnly = false }: ToolPropertiesProps) => {
  const owner = useMemo(() => ({ kind: tool, id: entity.id, own: true }), [tool, entity.id]);
  const editing = entity.can.edit && !readOnly && !entity.archived_at;
  const env = usePropertyEnv({
    initiativeId: entity.initiative_id,
    owner,
    enabled: editing && entity.initiative_id !== null,
  });
  if (entity.initiative_id === null) return null;
  return (
    <PropertiesField
      saves={itemSaves(saves ?? propertySaves[tool as ContentKind], entity.id)}
      env={env}
      id={entity.id}
      properties={entity.properties ?? []}
      readOnly={!editing}
      initiativeId={entity.initiative_id}
      owner={owner}
      canOpen={{ tool, id: entity.id }}
      updatedAt={entity.updated_at}
    />
  );
};
