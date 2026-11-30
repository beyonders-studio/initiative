/**
 * Editing state for one dashboard's canvas.
 *
 * Holds the definition being edited locally and pushes it to the API on a
 * debounce, because a drag fires a layout change on every settle and each one is
 * a whole-definition PATCH. Local state is the source of truth while edits are
 * in flight; the server's normalized response takes over once they land, which
 * is what makes clamping and validation authoritative without the canvas
 * flickering back mid-drag.
 *
 * No CRDT here on purpose: a dashboard layout is small and rarely co-edited, so
 * last-write-wins on the row is the right cost — unlike files.
 */

import { useCallback, useMemo } from "react";

import type { DashboardRead, WidgetCatalog } from "@/api/generated/initiativeAPI.schemas";
import { useUpdateDashboard } from "@/hooks/useDashboards";
import { useDraftSave } from "@/hooks/useDraftSave";
import {
  addWidget as addWidgetTo,
  type DashboardDefinition,
  type DefinitionWidget,
  definitionsEqual,
  pruneConfig,
  readConfig,
  readDefinition,
  removeWidget as removeWidgetFrom,
  updateWidget as updateWidgetIn,
} from "@/lib/widgets/definition";

export interface DashboardEditor {
  definition: DashboardDefinition;
  config: ReturnType<typeof readConfig>;
  isSaving: boolean;
  addWidget: (typeOrPreset: string, source: string, options?: Record<string, string>) => void;
  removeWidget: (widgetId: string) => void;
  updateWidget: (widgetId: string, patch: Partial<DefinitionWidget>) => void;
  replaceDefinition: (next: DashboardDefinition) => void;
}

export function useDashboardEditor(
  dashboard: DashboardRead | undefined,
  catalog: WidgetCatalog | undefined,
  canEdit: boolean
): DashboardEditor {
  const update = useUpdateDashboard(dashboard?.id ?? 0);
  const stored = useMemo(() => readDefinition(dashboard?.definition), [dashboard?.definition]);
  const config = useMemo(() => readConfig(dashboard?.config), [dashboard?.config]);
  // Each save is a whole-definition PATCH, so two in flight together could
  // commit in either order and leave the older layout authoritative; the API
  // carries no revision to check. Last-write-wins between editors is
  // accepted; one editor racing itself is not, which the queue sees to. The
  // mutation seeds the dashboard's cache with its answer, so handing the
  // canvas back to the server's copy shows this save's layout, clamped.
  const draft = useDraftSave(
    stored,
    (next) =>
      update.mutateAsync({
        // The API types these JSON columns as open records; the shapes they
        // actually hold are `definition.ts`'s, and the server re-validates.
        definition: next as unknown as Record<string, unknown>,
        config: pruneConfig(next, config) as unknown as Record<string, unknown>,
      }),
    { blocked: () => !canEdit || dashboard === undefined, release: true }
  );
  const definition = draft.value;
  const apply = draft.change;

  return {
    definition,
    config,
    isSaving: draft.status === "saving",
    addWidget: useCallback(
      (typeOrPreset: string, source: string, options?: Record<string, string>) =>
        apply(addWidgetTo(definition, catalog, typeOrPreset, source, options)),
      [apply, definition, catalog]
    ),
    removeWidget: useCallback(
      (widgetId: string) => apply(removeWidgetFrom(definition, widgetId)),
      [apply, definition]
    ),
    updateWidget: useCallback(
      (widgetId: string, patch: Partial<DefinitionWidget>) =>
        apply(updateWidgetIn(definition, widgetId, patch)),
      [apply, definition]
    ),
    replaceDefinition: useCallback(
      (next: DashboardDefinition) => {
        // Layout callbacks fire constantly; only a real change is worth a save.
        if (definitionsEqual(next, definition)) return;
        apply(next);
      },
      [apply, definition]
    ),
  };
}
