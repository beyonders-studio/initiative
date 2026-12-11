import { INSERT_TABLE_COMMAND } from "@lexical/table";
import type { LexicalEditor } from "lexical";
import { type JSX, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { DialogFooter } from "@/ui/dialog";
import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { cn } from "@/ui/lib/utils";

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

export function InsertTableDialog({
  activeEditor,
  onClose,
}: {
  activeEditor: LexicalEditor;
  onClose: () => void;
}): JSX.Element {
  const { t } = useTranslation("editor");
  const [rows, setRows] = useState("5");
  const [columns, setColumns] = useState("5");
  const [isDisabled, setIsDisabled] = useState(true);

  useEffect(() => {
    const row = Number(rows);
    const column = Number(columns);
    if (row && row > 0 && row <= 500 && column && column > 0 && column <= 50) {
      setIsDisabled(false);
    } else {
      setIsDisabled(true);
    }
  }, [rows, columns]);

  const onClick = () => {
    activeEditor.dispatchCommand(INSERT_TABLE_COMMAND, {
      columns,
      rows,
    });

    onClose();
  };

  return (
    <>
      <div className="grid gap-4">
        <Field label={t("tableDialog.rows")}>
          <Input
            placeholder={t("tableDialog.rowsPlaceholder")}
            onChange={(e) => setRows(e.target.value)}
            value={rows}
            data-test-id="table-modal-rows"
            type="number"
          />
        </Field>
        <Field label={t("tableDialog.columns")}>
          <Input
            placeholder={t("tableDialog.columnsPlaceholder")}
            onChange={(e) => setColumns(e.target.value)}
            value={columns}
            data-test-id="table-modal-columns"
            type="number"
          />
        </Field>
      </div>
      <DialogFooter data-test-id="table-model-confirm-insert">
        <Button disabled={isDisabled} onClick={onClick}>
          {t("tableDialog.confirm")}
        </Button>
      </DialogFooter>
    </>
  );
}
