/**
 * The dashboard widgets over a sheet's cells, and placing one.
 *
 * Each is the dashboard's widget, drawn by the dashboard's own code in a box
 * over the cells it covers, on the grid's scrolling layer so it scrolls with
 * them (`PlacedBox`).
 *
 * Its editors read what they are writing, as the settings dialog's preview
 * does, since the room saves the file only every so often; everybody else
 * reads what the file saved, by the widget's id.
 *
 * Loaded once a sheet has a widget or somebody asks for one, so the widgets'
 * code stays out of the spreadsheet's chunk. The boxes are portalled onto the
 * grid, so their events reach this component rather than the grid's own
 * keyboard and clipboard handlers.
 */

import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import type * as Y from "yjs";

import type { QueryBuildRequest } from "@/api/generated/initiativeAPI.schemas";
import { DashboardWidget } from "@/components/tools/dashboards/DashboardWidget";
import { WidgetConfigDialog } from "@/components/tools/dashboards/WidgetConfigDialog";
import { WidgetPicker } from "@/components/tools/dashboards/WidgetPicker";
import { useWidgetCatalog } from "@/hooks/useDashboards";
import { toast } from "@/lib/mascotToast";
import { referenceRef } from "@/lib/smartChips";
import { MAX_COLS, MAX_ROWS } from "@/lib/spreadsheet/bounds";
import { type SheetWidget, widgetRange } from "@/lib/spreadsheet/content";
import type { CellRange } from "@/lib/spreadsheet/coords";
import { SPREADSHEET_ORIGINS } from "@/lib/spreadsheet/origins";
import type { SheetId } from "@/lib/spreadsheet/sheets";
import { writeWidget } from "@/lib/spreadsheet/workbookDoc";
import { catalogEntry, MAX_WIDGETS, newPlacedWidgetId, newWidget } from "@/lib/widgets/definition";
import { widgetHeight } from "@/lib/widgets/size";

import { type BoxGrid, PlacedBox } from "./PlacedBox";
import { ROW_HEIGHT } from "./useSpreadsheetResize";

export interface SpreadsheetWidgetsProps extends BoxGrid {
  doc: Y.Doc;
  sheetId: SheetId;
  /** The file the workbook is, and its initiative: its widgets read through
   *  it, from that initiative alone. */
  file: { id: number; initiativeId: number };
  /** The sheet's widgets, by id. */
  widgets: Record<string, SheetWidget>;
  /** How many the whole workbook holds. */
  count: number;
  canEdit: boolean;
  /** The grid's scrolling layer, which the boxes are drawn on. */
  layer: HTMLElement | null;
  /** A widget asked for: placed beside the cells ``beside``, reading the
   *  cells ``range`` names, as the query builder writes a range. */
  inserting: { beside: CellRange; range: string } | null;
  /** The picker is done, with a widget placed or without. */
  onInserted: () => void;
}

export default function SpreadsheetWidgets({
  doc,
  sheetId,
  file,
  widgets,
  count,
  canEdit,
  layer,
  inserting,
  onInserted,
  ...grid
}: SpreadsheetWidgetsProps) {
  const { t } = useTranslation("dashboards");
  const catalog = useWidgetCatalog().data;
  const [configuring, setConfiguring] = useState<string | null>(null);
  const subject = referenceRef("file", file.id);
  const write = (id: string, next: Parameters<typeof writeWidget>[3]) =>
    writeWidget(doc, sheetId, id, next, SPREADSHEET_ORIGINS.WIDGET);

  const full = inserting !== null && count >= MAX_WIDGETS;
  useEffect(() => {
    if (!full) return;
    toast.info(t("canvas.widgetCap", { max: MAX_WIDGETS }));
    onInserted();
  }, [full, onInserted, t]);

  const boxes = Object.entries(widgets).map(([id, placed]) => (
    <PlacedBox
      key={id}
      range={widgetRange(placed)}
      canEdit={canEdit}
      onMove={(range) => write(id, { range })}
      {...grid}
    >
      <DashboardWidget
        widget={{ ...placed.widget, id }}
        binding={placed.widget.binding}
        initiativeId={file.initiativeId}
        subject={subject}
        saved={!canEdit}
        canEdit={canEdit}
        movable={canEdit}
        onConfigure={() => setConfiguring(id)}
        onRemove={() => write(id, null)}
      />
    </PlacedBox>
  ));

  const configured = configuring ? widgets[configuring] : undefined;

  return (
    <>
      {layer && createPortal(boxes, layer)}
      {canEdit && (
        <WidgetConfigDialog
          widget={configuring && configured ? { ...configured.widget, id: configuring } : null}
          catalog={catalog}
          initiativeId={file.initiativeId}
          subject={subject}
          open={configured !== undefined}
          onOpenChange={(open) => !open && setConfiguring(null)}
          onSave={(patch) =>
            configuring &&
            configured &&
            write(configuring, { widget: { ...configured.widget, ...patch } })
          }
        />
      )}
      {canEdit && inserting && !full && (
        <WidgetPicker
          catalog={catalog}
          open
          onOpenChange={(open) => !open && onInserted()}
          onAdd={(type, source, options) => {
            const { id, ...widget } = newWidget(
              catalog,
              newPlacedWidgetId(),
              type,
              source,
              options
            );
            // Beside the selection, not over it, about as big as on a
            // dashboard; its settings open on a count of the selection.
            const entry = catalogEntry(catalog, widget.type);
            const rows = Math.max(1, Math.round(widgetHeight(entry?.default_h) / ROW_HEIGHT));
            const cols = entry?.default_w ?? 6;
            const r1 = Math.min(inserting.beside.r1, MAX_ROWS - rows);
            const c1 = Math.min(inserting.beside.c2 + 1, MAX_COLS - cols);
            const spec: QueryBuildRequest = {
              sheet: { file: file.id, range: inserting.range },
              columns: [{ field: "*", aggregate: "count", alias: "count" }],
              where: [],
              group_by: [],
            };
            write(id, {
              range: { r1, c1, r2: r1 + rows - 1, c2: c1 + cols - 1 },
              // A summary names a thing rather than a selection's rows.
              widget:
                source === "query" ? { ...widget, binding: { ...widget.binding, spec } } : widget,
            });
            setConfiguring(id);
          }}
        />
      )}
    </>
  );
}
