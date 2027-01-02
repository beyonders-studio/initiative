import { FilterX, ListChecks, X } from "lucide-react";
import { useState } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";

import type { CellRange, CellValue } from "@/lib/spreadsheet/coords";
import { type FilterPanel, filterPanelRange } from "@/lib/spreadsheet/filterPanels";
import { type ColumnFilter, filteredRows, filterKey } from "@/lib/spreadsheet/filters";
import { type SheetTable, tableBody } from "@/lib/spreadsheet/tables";
import { Button } from "@/ui/button";
import { cn } from "@/ui/lib/utils";

import { type BoxGrid, PlacedBox } from "./PlacedBox";
import { columnValues } from "./useSpreadsheetFilters";

const NONE: ReadonlySet<number> = new Set();

/** One panel: a button for each value of its column, pressed while the value
 *  shows. Choosing one shows it alone, or with Ctrl or the panel's own switch
 *  adds it to the others or takes it from them. */
const Panel = ({
  title,
  values,
  filter,
  reached,
  show,
  canEdit,
  onFilter,
  onRemove,
}: {
  title: string;
  values: ReadonlyMap<string, CellValue>;
  filter: ColumnFilter | undefined;
  /** The values the other filters leave something of. */
  reached: ReadonlyMap<string, CellValue>;
  show: (value: CellValue) => string;
  canEdit: boolean;
  onFilter: (filter: ColumnFilter | undefined) => void;
  onRemove: () => void;
}) => {
  const { t } = useTranslation("files");
  const [several, setSeveral] = useState(false);
  const chosen = filter?.values
    ? new Set([...filter.values.map(filterKey), ...(filter.blanks ? [""] : [])])
    : null;
  const choose = (key: string, add: boolean) => {
    let next = new Set([key]);
    if (add) {
      next = new Set(chosen ?? values.keys());
      if (!next.delete(key)) next.add(key);
    } else if (chosen?.size === 1 && chosen.has(key)) {
      next = new Set();
    }
    // None left shows them all, as all of them does.
    if (next.size === 0 || [...values.keys()].every((each) => next.has(each))) {
      onFilter(undefined);
      return;
    }
    const kept = [...values].filter(([each, value]) => value !== null && next.has(each));
    onFilter({
      values: kept.map(([, value]) => value as string | number | boolean),
      ...(next.has("") ? { blanks: true } : {}),
    });
  };
  return (
    <section
      aria-label={title}
      className="flex h-full flex-col overflow-hidden rounded-lg border border-border bg-card text-card-foreground shadow-sm"
    >
      <header
        data-canvas-handle=""
        className={cn(
          "flex items-center gap-0.5 border-b py-1 pr-1 pl-2",
          canEdit && "cursor-move"
        )}
      >
        <span className="min-w-0 flex-1 truncate font-medium text-sm">{title}</span>
        {canEdit && (
          <>
            <Button
              variant="ghost"
              size="icon-sm"
              aria-pressed={several}
              className="size-6 aria-pressed:bg-accent"
              title={t("spreadsheet.filterPanel.several")}
              aria-label={t("spreadsheet.filterPanel.several")}
              onClick={() => setSeveral(!several)}
            >
              <ListChecks />
            </Button>
            <Button
              variant="ghost"
              size="icon-sm"
              className="size-6"
              disabled={!filter}
              title={t("spreadsheet.filter.clear")}
              aria-label={t("spreadsheet.filter.clear")}
              onClick={() => onFilter(undefined)}
            >
              <FilterX />
            </Button>
            <Button
              variant="ghost"
              size="icon-sm"
              className="size-6"
              title={t("spreadsheet.filterPanel.remove")}
              aria-label={t("spreadsheet.filterPanel.remove")}
              onClick={onRemove}
            >
              <X />
            </Button>
          </>
        )}
      </header>
      <div className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto p-1.5">
        {[...values].map(([key, value]) => {
          const on = !filter || Boolean(chosen?.has(key));
          return (
            <button
              key={key}
              type="button"
              disabled={!canEdit}
              aria-pressed={on}
              onClick={(event) => choose(key, several || event.ctrlKey || event.metaKey)}
              className={cn(
                "shrink-0 truncate rounded-md border px-2 py-1 text-left text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring",
                on
                  ? "border-primary/30 bg-primary/15 enabled:hover:bg-primary/25"
                  : "border-border bg-background text-muted-foreground enabled:hover:bg-accent",
                !reached.has(key) && "opacity-50"
              )}
            >
              {value === null ? t("spreadsheet.filter.blanks") : show(value)}
            </button>
          );
        })}
      </div>
    </section>
  );
};

/** A sheet's filter panels, drawn over its cells on the grid's scrolling
 *  layer. */
export const SpreadsheetFilterPanels = ({
  panels,
  tables,
  nameOf,
  valueAt,
  show,
  canEdit,
  layer,
  onFilter,
  onMove,
  onRemove,
  ...grid
}: BoxGrid & {
  panels: Record<string, FilterPanel>;
  tables: Record<string, SheetTable>;
  /** What a table's column is called. */
  nameOf: (table: SheetTable, column: number) => string;
  valueAt: (row: number, col: number) => CellValue | undefined;
  /** A value as the cells of column ``col`` of ``table`` show it. */
  show: (table: SheetTable, column: number, value: CellValue) => string;
  canEdit: boolean;
  layer: HTMLElement | null;
  onFilter: (table: string, column: number, filter: ColumnFilter | undefined) => void;
  onMove: (id: string, range: CellRange) => void;
  onRemove: (id: string) => void;
}) =>
  layer &&
  createPortal(
    Object.entries(panels).map(([id, panel]) => {
      const table = tables[panel.table];
      const body = tableBody(table);
      const col = body.c1 + panel.column;
      const others = new Set(filteredRows(body, table.filters, valueAt, panel.column));
      const valuesOver = (skipped: ReadonlySet<number>) =>
        columnValues(body, col, skipped, valueAt, filterKey);
      const values = valuesOver(NONE);
      return (
        <PlacedBox
          key={id}
          range={filterPanelRange(panel)}
          canEdit={canEdit}
          onMove={(range) => onMove(id, range)}
          {...grid}
        >
          <Panel
            title={panel.title ?? nameOf(table, panel.column)}
            values={values}
            filter={table.filters?.[panel.column]}
            reached={others.size > 0 ? valuesOver(others) : values}
            show={(value) => show(table, panel.column, value)}
            canEdit={canEdit}
            onFilter={(filter) => onFilter(panel.table, panel.column, filter)}
            onRemove={() => onRemove(id)}
          />
        </PlacedBox>
      );
    }),
    layer
  );
