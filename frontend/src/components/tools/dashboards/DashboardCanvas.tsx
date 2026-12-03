/**
 * A dashboard's canvas — many widgets, freely arranged.
 *
 * It is the home page's canvas (`WidgetCanvas`). Layout is part of the
 * definition, so arranging a dashboard is *authoring*: it writes the
 * dashboard's own row and takes DAC write, which is why a viewer without it
 * gets a static grid rather than a disabled-looking one. Narrow, the widgets
 * stack, each at the height it was placed at, since a chart fills its box.
 */

import { useTranslation } from "react-i18next";

import type { WidgetCatalog } from "@/api/generated/initiativeAPI.schemas";
import { WidgetCanvas } from "@/components/canvas/WidgetCanvas";
import {
  applyLayout,
  catalogEntry,
  type DashboardConfig,
  type DashboardDefinition,
  effectiveBinding,
} from "@/lib/widgets/definition";
import { CardGridSkeleton, SkeletonRegion } from "@/ui/page-skeletons";

import { DashboardWidget } from "./DashboardWidget";

export interface DashboardCanvasProps {
  definition: DashboardDefinition;
  config: DashboardConfig;
  catalog: WidgetCatalog | undefined;
  /** The dashboard's own initiative. Every widget reads within it. */
  initiativeId: number | null | undefined;
  /** The dashboard row. Only `plugin` widgets need it — their data is community-level,
   *  so the proxy is told which initiative-scoped surface is asking. A preview
   *  has none, which is one of the reasons it fetches nothing. */
  dashboardId?: number;
  /** DAC write on this dashboard. Arranging is authoring. */
  canEdit: boolean;
  /** Render every widget from the sample library instead of its binding — the
   *  marketplace preview's and a list card's mode. Nothing is fetched; see
   *  `DashboardWidget`. */
  sampleData?: boolean;
  /** The dashboard row is still on its way. The canvas is the only region that
   *  shows this — the page around it is already correct and must not flicker. */
  isLoading?: boolean;
  onLayoutChange: (next: DashboardDefinition) => void;
  onConfigureWidget?: (widgetId: string) => void;
  onRemoveWidget?: (widgetId: string) => void;
}

export function DashboardCanvas({
  definition,
  config,
  catalog,
  initiativeId,
  dashboardId,
  canEdit,
  sampleData,
  isLoading,
  onLayoutChange,
  onConfigureWidget,
  onRemoveWidget,
}: DashboardCanvasProps) {
  const { t } = useTranslation("dashboards");

  return (
    <WidgetCanvas
      widgets={definition.widgets}
      arranging={canEdit && !isLoading}
      minimum={(widget) => {
        const entry = catalogEntry(catalog, widget.type);
        return { minW: entry?.min_w ?? 1, minH: entry?.min_h ?? 1 };
      }}
      keepHeight
      placeholder={
        isLoading ? (
          <SkeletonRegion>
            <CardGridSkeleton count={4} />
          </SkeletonRegion>
        ) : definition.widgets.length ? undefined : (
          // Inside the canvas, so an author still sees the dot grid behind it.
          <div className="absolute inset-0 flex items-center justify-center p-6 text-center text-muted-foreground text-sm">
            <span className="space-y-1">
              <span className="block font-medium text-foreground text-sm">{t("canvas.empty")}</span>
              <span className="block">
                {canEdit ? t("canvas.emptyHint") : t("canvas.emptyReadOnly")}
              </span>
            </span>
          </div>
        )
      }
      onArrange={(placed) => onLayoutChange(applyLayout(definition, catalog, [...placed]))}
      renderWidget={(widget) => (
        <DashboardWidget
          widget={widget}
          binding={effectiveBinding(widget, config)}
          initiativeId={initiativeId}
          dashboardId={dashboardId}
          canEdit={canEdit}
          sampleData={sampleData}
          onConfigure={onConfigureWidget}
          onRemove={onRemoveWidget}
        />
      )}
    />
  );
}
