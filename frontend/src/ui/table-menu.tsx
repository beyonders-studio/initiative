/** What any editor with tables offers for them: their commands, and the grid
 *  that puts one in. */

import {
  $computeTableMapSkipCellCheck,
  $deleteTableColumnAtSelection,
  $deleteTableRowAtSelection,
  $insertTableColumnAtSelection,
  $insertTableRowAtSelection,
  $isSimpleTable,
  $moveTableColumn,
  $moveTableRow,
  INSERT_TABLE_COMMAND,
} from "@lexical/table";
import type { LexicalEditor } from "lexical";
import {
  ArrowDownAZIcon,
  ArrowDownIcon,
  ArrowDownToLine,
  ArrowDownZAIcon,
  ArrowLeftIcon,
  ArrowLeftToLine,
  ArrowRightIcon,
  ArrowRightToLine,
  ArrowUpIcon,
  ArrowUpToLine,
  type LucideIcon,
  Trash2Icon,
} from "lucide-react";
import { type JSX, useState } from "react";
import { useTranslation } from "react-i18next";

import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { cn } from "@/ui/lib/utils";
import { $selectedTable, $sortTable, type SelectedTable } from "@/ui/table-editing";

/** The commands any table has, by group, in the order every menu shows them.
 *  Each is also its words' key under `tableCommands`. */
export const TABLE_EDIT_GROUPS = {
  insert: ["insertRowsAbove", "insertRowsBelow", "insertColumnsLeft", "insertColumnsRight"],
  delete: ["deleteRows", "deleteColumns", "deleteTable"],
  sort: ["sortAscending", "sortDescending"],
  move: ["moveRowUp", "moveRowDown", "moveColumnLeft", "moveColumnRight"],
} as const;
export type TableEditId = (typeof TABLE_EDIT_GROUPS)[keyof typeof TABLE_EDIT_GROUPS][number];

export interface TableEdit {
  Icon: LucideIcon;
  run: () => void;
  /** How many rows or columns it is for, which its words say. */
  count?: number;
  active?: boolean;
  /** False for one that can't apply now. */
  shown?: boolean;
}

/** Runs `act` on the table the selection is in when it is chosen. */
export const onSelectedTable = (editor: LexicalEditor, act: (now: SelectedTable) => void) => () =>
  editor.update(() => {
    const now = $selectedTable();
    if (now) act(now);
  });

/**
 * What can be done to the rows and columns `selected` covers. Each runs on the
 * selection as it is when chosen. Sorting and moving are for a table without
 * merged cells, which a reorder would tear.
 */
export function $tableEdits(
  editor: LexicalEditor,
  selected: SelectedTable
): Record<TableEditId, TableEdit> {
  const { table, top, left, bottom, right } = selected;
  const [map] = $computeTableMapSkipCellCheck(table, null, null);
  const rows = bottom - top + 1;
  const columns = right - left + 1;
  const simple = $isSimpleTable(table);
  const onTable = (act: (now: SelectedTable) => void) => onSelectedTable(editor, act);
  const times = (count: number, act: () => void) => () =>
    editor.update(() => {
      for (let i = 0; i < count; i++) act();
    });
  return {
    insertRowsAbove: {
      Icon: ArrowUpToLine,
      count: rows,
      run: times(rows, () => $insertTableRowAtSelection(false)),
    },
    insertRowsBelow: {
      Icon: ArrowDownToLine,
      count: rows,
      run: times(rows, () => $insertTableRowAtSelection(true)),
    },
    insertColumnsLeft: {
      Icon: ArrowLeftToLine,
      count: columns,
      run: times(columns, () => $insertTableColumnAtSelection(false)),
    },
    insertColumnsRight: {
      Icon: ArrowRightToLine,
      count: columns,
      run: times(columns, () => $insertTableColumnAtSelection(true)),
    },
    deleteRows: { Icon: Trash2Icon, count: rows, run: times(1, $deleteTableRowAtSelection) },
    deleteColumns: {
      Icon: Trash2Icon,
      count: columns,
      run: times(1, $deleteTableColumnAtSelection),
    },
    deleteTable: { Icon: Trash2Icon, run: onTable(({ table }) => table.remove()) },
    sortAscending: {
      Icon: ArrowDownAZIcon,
      shown: simple,
      run: onTable(({ table, left }) => $sortTable(table, left, false)),
    },
    sortDescending: {
      Icon: ArrowDownZAIcon,
      shown: simple,
      run: onTable(({ table, left }) => $sortTable(table, left, true)),
    },
    // The selected rows or columns move as one block, past the one beside it.
    moveRowUp: {
      Icon: ArrowUpIcon,
      shown: simple && top > 0,
      run: onTable(({ table, top, bottom }) => $moveTableRow(table, top - 1, bottom)),
    },
    moveRowDown: {
      Icon: ArrowDownIcon,
      shown: simple && bottom < map.length - 1,
      run: onTable(({ table, top, bottom }) => $moveTableRow(table, bottom + 1, top)),
    },
    moveColumnLeft: {
      Icon: ArrowLeftIcon,
      shown: simple && left > 0,
      run: onTable(({ table, left, right }) => $moveTableColumn(table, left - 1, right)),
    },
    moveColumnRight: {
      Icon: ArrowRightIcon,
      shown: simple && right < (map[0]?.length ?? 0) - 1,
      run: onTable(({ table, left, right }) => $moveTableColumn(table, right + 1, left)),
    },
  };
}

/** Word's grid: ten columns by eight rows. */
const GRID_COLUMNS = 10;
const GRID_ROWS = 8;

const ARROW_STEPS: Record<string, [rows: number, columns: number]> = {
  ArrowUp: [-1, 0],
  ArrowDown: [1, 0],
  ArrowLeft: [0, -1],
  ArrowRight: [0, 1],
};

/**
 * Insert › Table's grid, as Word and Google Docs draw it: the size under the
 * pointer, or grown and shrunk with the arrow keys, inserted on a click or
 * Enter. At the grid's edge an arrow does what it does in any menu.
 */
export function TableSizeGrid({ editor }: { editor: LexicalEditor }): JSX.Element {
  const { t } = useTranslation("editor");
  const [size, setSize] = useState({ rows: 1, columns: 1 });
  const label = t("tableGrid.size", size);

  return (
    <DropdownMenuItem
      aria-label={label}
      className="flex-col items-start"
      onSelect={() =>
        editor.dispatchCommand(INSERT_TABLE_COMMAND, {
          rows: String(size.rows),
          columns: String(size.columns),
        })
      }
      onKeyDown={(event) => {
        const [down, across] = ARROW_STEPS[event.key] ?? [0, 0];
        const rows = size.rows + down;
        const columns = size.columns + across;
        if (rows === size.rows && columns === size.columns) return;
        if (rows < 1 || rows > GRID_ROWS || columns < 1 || columns > GRID_COLUMNS) return;
        event.preventDefault();
        event.stopPropagation();
        setSize({ rows, columns });
      }}
    >
      <div
        aria-hidden
        className="grid gap-0.5"
        style={{ gridTemplateColumns: `repeat(${GRID_COLUMNS}, 1rem)` }}
      >
        {Array.from({ length: GRID_ROWS * GRID_COLUMNS }, (_, index) => {
          const rows = Math.floor(index / GRID_COLUMNS) + 1;
          const columns = (index % GRID_COLUMNS) + 1;
          return (
            <div
              key={index}
              className={cn(
                "size-4 rounded-sm border",
                rows <= size.rows && columns <= size.columns
                  ? "border-primary bg-primary/20"
                  : "bg-background"
              )}
              onPointerEnter={() => setSize({ rows, columns })}
            />
          );
        })}
      </div>
      <span className="text-muted-foreground text-xs">{label}</span>
    </DropdownMenuItem>
  );
}
