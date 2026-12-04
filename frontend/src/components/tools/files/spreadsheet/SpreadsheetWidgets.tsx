/**
 * The dashboard widgets over a sheet's cells, and placing one.
 *
 * Each is the dashboard's widget, drawn by the dashboard's own code in a box
 * over the cells it covers, on the grid's scrolling layer so it scrolls with
 * them. Its editors move it by its header and size it by its corner, a whole
 * cell at a time, and the document is written once, when the drag ends.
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

import { type PointerEvent, useEffect, useState } from "react";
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
import { cn } from "@/ui/lib/utils";

import { ROW_HEIGHT } from "./useSpreadsheetResize";

export interface SpreadsheetWidgetsProps {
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
  /** Where a block of cells is drawn on that layer. */
  boxOf: (range: CellRange) => { left: number; top: number; width: number; height: number };
  colWidth: (col: number) => number;
  rowHeight: (row: number) => number;
  /** How far the grid is drawn: a widget is moved and sized inside it. */
  bounds: { rows: number; cols: number };
  /** A widget asked for: placed beside the cells ``beside``, reading the
   *  cells ``range`` names, as the query builder writes a range. */
  inserting: { beside: CellRange; range: string } | null;
  /** The picker is done, with a widget placed or without. */
  onInserted: () => void;
}

/** The boundary ``delta`` pixels on from line boundary ``from``, to the
 *  nearest whole line and between ``0`` and ``max``: line ``i`` lies between
 *  boundaries ``i`` and ``i + 1``. */
const snap = (from: number, delta: number, size: (line: number) => number, max: number) => {
  let at = from;
  let rest = delta;
  while (rest > 0 && at < max && rest >= size(at) / 2) rest -= size(at++);
  while (rest < 0 && at > 0 && -rest >= size(at - 1) / 2) rest += size(--at);
  return at;
};

const same = (a: CellRange, b: CellRange) =>
  a.r1 === b.r1 && a.c1 === b.c1 && a.r2 === b.r2 && a.c2 === b.c2;

interface Drag {
  id: string;
  /** Sizing it from its corner, rather than moving it. */
  corner: boolean;
  x: number;
  y: number;
  from: CellRange;
  range: CellRange;
}

export default function SpreadsheetWidgets({
  doc,
  sheetId,
  file,
  widgets,
  count,
  canEdit,
  layer,
  boxOf,
  colWidth,
  rowHeight,
  bounds,
  inserting,
  onInserted,
}: SpreadsheetWidgetsProps) {
  const { t } = useTranslation("dashboards");
  const catalog = useWidgetCatalog().data;
  const [configuring, setConfiguring] = useState<string | null>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const subject = referenceRef("file", file.id);
  const write = (id: string, next: Parameters<typeof writeWidget>[3]) =>
    writeWidget(doc, sheetId, id, next, SPREADSHEET_ORIGINS.WIDGET);

  const full = inserting !== null && count >= MAX_WIDGETS;
  useEffect(() => {
    if (!full) return;
    toast.info(t("canvas.widgetCap", { max: MAX_WIDGETS }));
    onInserted();
  }, [full, onInserted, t]);

  /** Where a drag has taken its widget, a whole cell at a time. */
  const dragged = ({ corner, from, x, y }: Drag, event: PointerEvent): CellRange => {
    const dx = event.clientX - x;
    const dy = event.clientY - y;
    if (corner) {
      return {
        ...from,
        r2: Math.max(from.r1, snap(from.r2 + 1, dy, rowHeight, bounds.rows) - 1),
        c2: Math.max(from.c1, snap(from.c2 + 1, dx, colWidth, bounds.cols) - 1),
      };
    }
    const height = from.r2 - from.r1;
    const width = from.c2 - from.c1;
    const r1 = snap(from.r1, dy, rowHeight, Math.max(0, bounds.rows - 1 - height));
    const c1 = snap(from.c1, dx, colWidth, Math.max(0, bounds.cols - 1 - width));
    return { r1, c1, r2: r1 + height, c2: c1 + width };
  };

  const boxes = Object.entries(widgets).map(([id, placed]) => {
    const moving = drag?.id === id ? drag : null;
    return (
      <div
        key={id}
        className={cn("group/box absolute z-[4] p-px", moving && "opacity-80")}
        style={boxOf(moving?.range ?? widgetRange(placed))}
        onPointerDown={(event) => {
          const target = event.target as HTMLElement;
          const corner = target.closest("[data-corner]") !== null;
          const header = target.closest("[data-canvas-handle]") && !target.closest("button");
          if (!canEdit || event.button !== 0 || !(corner || header)) return;
          event.preventDefault();
          event.currentTarget.setPointerCapture(event.pointerId);
          const from = widgetRange(placed);
          setDrag({ id, corner, x: event.clientX, y: event.clientY, from, range: from });
        }}
        onPointerMove={(event) => {
          if (!moving) return;
          const range = dragged(moving, event);
          if (!same(range, moving.range)) setDrag({ ...moving, range });
        }}
        onPointerUp={() => {
          if (!moving) return;
          setDrag(null);
          if (!same(moving.range, moving.from)) write(id, { range: moving.range });
        }}
        onPointerCancel={() => setDrag(null)}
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
        {canEdit && (
          <div
            data-corner=""
            aria-hidden
            className="absolute right-0 bottom-0 h-3 w-3 cursor-se-resize rounded-br-lg border-primary border-r-2 border-b-2 opacity-0 transition-opacity group-hover/box:opacity-100"
          />
        )}
      </div>
    );
  });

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
          widgetCount={count}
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
