import { useSearch } from "@tanstack/react-router";
import { Plus } from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { ContentKind, Tool } from "@/api/generated/initiativeAPI.schemas";
import { ToolCommentsPanel } from "@/components/comments/ToolCommentsPanel";
import { ToolRelationsPanel } from "@/components/entities/ToolRelationsPanel";
import { useRegisterPrimaryCreateAction } from "@/components/navigation/CreateActionContext";
import { DashboardCanvas } from "@/components/tools/dashboards/DashboardCanvas";
import { WidgetConfigDialog } from "@/components/tools/dashboards/WidgetConfigDialog";
import { WidgetPicker } from "@/components/tools/dashboards/WidgetPicker";
import { useVersionHistoryMenu } from "@/components/tools/history/VersionHistory";
import { ToolAccessStatus } from "@/components/tools/ToolAccessStatus";
import { ToolChest, ToolChestSegment } from "@/components/tools/ToolChest";
import { ToolItemPageMenu } from "@/components/tools/ToolItemMenu";
import { ToolPageHeader } from "@/components/tools/ToolPageHeader";
import { ToolProperties } from "@/components/tools/ToolProperties";
import { useCanonicalInitiativeId } from "@/hooks/useCanonicalInitiativeId";
import { DashboardControlsProvider } from "@/hooks/useDashboardControls";
import { useDashboardEditor } from "@/hooks/useDashboardEditor";
import { useDashboard, useUpdateDashboard, useWidgetCatalog } from "@/hooks/useDashboards";
import { useReadOnOpen } from "@/hooks/useNotifications";
import { useRecordOpen } from "@/hooks/usePersonalItems";
import { useRouteId } from "@/hooks/useRouteId";
import { useCommunityPath } from "@/lib/communityUrl";
import { referenceRef } from "@/lib/smartChips";
import { toolListRoute, toolSettingsRoute } from "@/lib/tools";
import { newControl, parseControlPicks } from "@/lib/widgets/controls";
import { type DashboardControl, MAX_WIDGETS, nextId, placesUsed } from "@/lib/widgets/definition";
import { Button } from "@/ui/button";
import { DetailHeaderSkeleton } from "@/ui/page-skeletons";

import { ControlSettingsDialog } from "./ControlSettingsDialog";
import { DashboardControlsBar } from "./DashboardControlsBar";
import { DashboardUpdateBadge } from "./DashboardUpdateBadge";

export function DashboardPage() {
  const { t } = useTranslation(["dashboards", "common"]);
  const dashboardId = useRouteId("dashboardId");
  const gp = useCommunityPath();

  const dashboardQuery = useDashboard(dashboardId);
  const dashboard = dashboardQuery.data;
  // The path supplies the initiative while this loads, but the entity is the
  // authority once it arrives — a URL naming a different one is corrected
  // rather than left to build links into an initiative it isn't in.
  const initiativeId = useCanonicalInitiativeId(dashboard?.initiative_id);

  // Track recently viewed dashboards for the layout header tabs bar — only
  // once the read succeeds (access checks passed).
  const viewedDashboardId = dashboard?.id;
  useReadOnOpen(Tool.dashboard, viewedDashboardId);
  useRecordOpen(Tool.dashboard, viewedDashboardId);

  const catalogQuery = useWidgetCatalog();
  // Arranging and binding are authoring — they write the dashboard's own row —
  // so the canvas is static without DAC write rather than merely looking it.
  const canEdit = Boolean(dashboard?.can.edit);
  const editor = useDashboardEditor(dashboard, catalogQuery.data, canEdit);
  const rename = useUpdateDashboard(dashboardId ?? 0);
  const history = useVersionHistoryMenu({
    kind: ContentKind.dashboard,
    item: dashboard ?? { id: dashboardId ?? 0 },
    canEdit,
    initiativeId: dashboard?.initiative_id ?? null,
    save: (patch) => rename.mutateAsync(patch),
  });
  // One "Add widget" for the header button and the app's create button alike.
  const [picking, setPicking] = useState(false);
  // Controls count toward the cap beside the widgets, as the server counts them.
  const atCap = placesUsed(editor.definition) >= MAX_WIDGETS;
  const canAddWidget = canEdit && catalogQuery.data !== undefined && !atCap;
  useRegisterPrimaryCreateAction(
    canAddWidget ? { run: () => setPicking(true), label: t("canvas.addWidget") } : null
  );
  const [configuringId, setConfiguringId] = useState<string | null>(null);
  const configuring =
    editor.definition.widgets.find((widget) => widget.id === configuringId) ?? null;

  // The reader's picks, from the address bar, for every tile and the bar.
  // Only the picks: the address may hold other routes' parameters too.
  const search = useSearch({ strict: false });
  const picks = useMemo(() => parseControlPicks(search), [search]);
  const controls = editor.definition.controls;
  const controlsValue = useMemo(() => ({ controls: controls ?? [], picks }), [controls, picks]);
  const [settingUp, setSettingUp] = useState<{
    control: DashboardControl;
    isNew: boolean;
  } | null>(null);

  if (dashboardId === null || dashboardQuery.isError) {
    return (
      <ToolAccessStatus
        error={dashboardQuery.error}
        keys="dashboards:"
        backTo={gp(toolListRoute(Tool.dashboard, initiativeId))}
        backLabel={t("backToDashboards")}
        entity={dashboardId === null ? undefined : { kind: "dashboard", id: dashboardId }}
      />
    );
  }

  // The page frame is correct as soon as the route resolves; only the canvas is
  // waiting on anything. Replacing the whole page with a spinner would throw the
  // breadcrumb, title, and toolbar away and rebuild them a moment later, which
  // is what made an ordinary load look like a reload.
  return (
    <DashboardControlsProvider value={controlsValue}>
      <div className="space-y-6">
        {dashboard ? (
          <ToolPageHeader
            tool={Tool.dashboard}
            initiativeId={dashboard.initiative_id}
            folderId={dashboard.folder_id}
            starId={dashboard.id}
            settingsTo={
              canEdit ? toolSettingsRoute(Tool.dashboard, initiativeId, dashboard.id) : undefined
            }
            properties={<ToolProperties tool={ContentKind.dashboard} entity={dashboard} />}
            chest={
              <ToolChest tool={Tool.dashboard} entity={dashboard}>
                <DashboardControlsBar
                  dashboard={dashboard}
                  controls={controlsValue.controls}
                  picks={picks}
                  canEdit={canEdit}
                  onSettings={(controlId) => {
                    const control = controlsValue.controls.find((held) => held.id === controlId);
                    if (control) setSettingUp({ control, isNew: false });
                  }}
                />
                <ToolChestSegment>
                  <div className="flex items-center gap-2">
                    <DashboardUpdateBadge dashboard={dashboard} canEdit={canEdit} />
                    {canEdit && (
                      <>
                        {atCap && (
                          <span className="text-muted-foreground text-xs">
                            {t("canvas.widgetCap", { max: MAX_WIDGETS })}
                          </span>
                        )}
                        <Button size="sm" disabled={!canAddWidget} onClick={() => setPicking(true)}>
                          <Plus className="h-4 w-4" />
                          {t("canvas.addWidget")}
                        </Button>
                        {editor.isSaving && (
                          <span className="text-muted-foreground text-xs">
                            {t("canvas.saving")}
                          </span>
                        )}
                      </>
                    )}
                  </div>
                </ToolChestSegment>
              </ToolChest>
            }
            title={dashboard.name}
            onRename={canEdit ? (name) => rename.mutateAsync({ name }) : undefined}
            titleExtras={
              <ToolItemPageMenu tool={Tool.dashboard} item={dashboard} history={history.item} />
            }
          >
            {dashboard.description && (
              <p className="text-muted-foreground text-sm">{dashboard.description}</p>
            )}
          </ToolPageHeader>
        ) : (
          <DetailHeaderSkeleton actions={0} description={false} />
        )}

        <DashboardCanvas
          definition={editor.definition}
          config={editor.config}
          catalog={catalogQuery.data}
          initiativeId={dashboard?.initiative_id}
          subject={dashboard ? referenceRef(Tool.dashboard, dashboard.id) : undefined}
          canEdit={canEdit}
          isLoading={!dashboard}
          onLayoutChange={editor.replaceDefinition}
          onConfigureWidget={setConfiguringId}
          onRemoveWidget={editor.removeWidget}
        />

        <ToolRelationsPanel
          tool={Tool.dashboard}
          entity={dashboard}
          canEdit={canEdit}
          entityTitle={dashboard?.name}
        />

        {dashboard != null && <ToolCommentsPanel tool={Tool.dashboard} entity={dashboard} />}

        <WidgetPicker
          catalog={catalogQuery.data}
          open={picking}
          onOpenChange={setPicking}
          onAdd={editor.addWidget}
          heldControls={controlsValue.controls.map((control) => control.type)}
          onAddControl={(type) =>
            setSettingUp({ control: newControl(type, nextId(editor.definition, "c")), isNew: true })
          }
        />
        {dashboard != null && (
          <WidgetConfigDialog
            widget={configuring}
            catalog={catalogQuery.data}
            initiativeId={dashboard.initiative_id}
            subject={referenceRef(Tool.dashboard, dashboard.id)}
            open={configuring !== null}
            onOpenChange={(next) => !next && setConfiguringId(null)}
            onSave={(patch) => configuringId && editor.updateWidget(configuringId, patch)}
          />
        )}
        <ControlSettingsDialog
          control={settingUp?.control ?? null}
          isNew={settingUp?.isNew ?? false}
          definition={editor.definition}
          open={settingUp !== null}
          onOpenChange={(next) => !next && setSettingUp(null)}
          onSave={editor.replaceDefinition}
        />
        {history.sheet}
      </div>
    </DashboardControlsProvider>
  );
}
