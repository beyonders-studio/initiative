import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import {
  $computeTableMapSkipCellCheck,
  $deleteTableColumnAtSelection,
  $deleteTableRowAtSelection,
  $getTableNodeFromLexicalNodeOrThrow,
  $insertTableColumnAtSelection,
  $insertTableRowAtSelection,
  $isTableCellNode,
  $isTableSelection,
  $mergeCells,
  $unmergeCell,
  TableCellHeaderStates,
  type TableCellNode,
} from "@lexical/table";
import { $findMatchingParent } from "@lexical/utils";
import { $getSelection, $isRangeSelection } from "lexical";
import {
  ArrowDownToLine,
  ArrowLeftToLine,
  ArrowRightToLine,
  ArrowUpToLine,
  ChevronDown,
  Heading,
  Merge,
  PaintBucket,
  Split,
  Trash2,
} from "lucide-react";
import { type CSSProperties, type ReactPortal, useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";

import type { BorderEdge, BorderPreset, CellStyle } from "@/ui/cell-format";
import {
  CellAlignControls,
  CellBorderControls,
  CellColorControls,
  CellStyleGallery,
} from "@/ui/cell-format-controls";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import {
  $borderCells,
  $getCellStyle,
  $selectedCells,
  $setCellStyle,
  previewCellStyle,
} from "@/ui/editor/extensions/table-cell-format-extension";
import { FontSizePicker } from "@/ui/font-size-picker";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";
import { themeVariables, useFileTheme } from "@/ui/theme";

interface MenuPosition {
  top: number;
  left: number;
  /** More than one cell is selected, so they can become one. */
  canMerge: boolean;
  /** The cell the caret is in spans more than itself. */
  canUnmerge: boolean;
  /** The format of the cell the selection starts in. */
  style: CellStyle;
}

/** The cell the caret is in. */
function $caretCell(): TableCellNode | null {
  const selection = $getSelection();
  if (!$isRangeSelection(selection)) return null;
  return $findMatchingParent(selection.anchor.getNode(), $isTableCellNode);
}

function TableActionMenuContainer({ anchorElem }: { anchorElem: HTMLElement }) {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const fileTheme = useFileTheme();
  const [position, setPosition] = useState<MenuPosition | null>(null);

  // Find the active table cell from the selection; only compute DOM position
  // when the cursor is actually inside a table to avoid unnecessary layout reads.
  const updatePosition = useCallback(() => {
    let cellKey: string | null = null;
    let canMerge = false;
    let canUnmerge = false;
    let style: CellStyle = {};

    editor.getEditorState().read(() => {
      const cells = $selectedCells();
      const [first] = cells;
      if (!first) return;
      cellKey = first.getKey();
      style = $getCellStyle(first);
      canMerge = cells.length > 1;
      canUnmerge =
        !$isTableSelection($getSelection()) && (first.getColSpan() > 1 || first.getRowSpan() > 1);
    });

    if (!cellKey) {
      setPosition((prev) => (prev === null ? prev : null));
      return;
    }

    const cellElement = editor.getElementByKey(cellKey);
    if (!cellElement) {
      setPosition((prev) => (prev === null ? prev : null));
      return;
    }

    const cellRect = cellElement.getBoundingClientRect();
    const anchorRect = anchorElem.getBoundingClientRect();
    setPosition({
      top: cellRect.top - anchorRect.top + 4,
      left: cellRect.right - anchorRect.left - 48,
      canMerge,
      canUnmerge,
      style,
    });
  }, [editor, anchorElem]);

  useEffect(() => {
    updatePosition();
    const unregister = editor.registerUpdateListener(() => updatePosition());
    anchorElem.addEventListener("scroll", updatePosition, true);
    return () => {
      unregister();
      anchorElem.removeEventListener("scroll", updatePosition, true);
    };
  }, [editor, updatePosition, anchorElem]);

  // ── Action handlers ─────────────────────────────────────────────────────

  const insertRowAbove = useCallback(() => {
    editor.update(() => {
      $insertTableRowAtSelection(false);
    });
  }, [editor]);

  const insertRowBelow = useCallback(() => {
    editor.update(() => {
      $insertTableRowAtSelection(true);
    });
  }, [editor]);

  const insertColumnLeft = useCallback(() => {
    editor.update(() => {
      $insertTableColumnAtSelection(false);
    });
  }, [editor]);

  const insertColumnRight = useCallback(() => {
    editor.update(() => {
      $insertTableColumnAtSelection(true);
    });
  }, [editor]);

  const deleteRow = useCallback(() => {
    editor.update(() => {
      $deleteTableRowAtSelection();
    });
  }, [editor]);

  const deleteColumn = useCallback(() => {
    editor.update(() => {
      $deleteTableColumnAtSelection();
    });
  }, [editor]);

  const mergeCells = useCallback(() => {
    editor.update(() => {
      const selection = $getSelection();
      if (!$isTableSelection(selection)) return;
      $mergeCells(selection.getNodes().filter($isTableCellNode));
    });
  }, [editor]);

  const unmergeCell = useCallback(() => {
    editor.update(() => {
      $unmergeCell();
    });
  }, [editor]);

  const deleteTable = useCallback(() => {
    editor.update(() => {
      const cell = $caretCell();
      if (cell) $getTableNodeFromLexicalNodeOrThrow(cell).remove();
    });
  }, [editor]);

  // Toggle the header state for the entire row containing the active cell
  const toggleHeaderRow = useCallback(() => {
    editor.update(() => {
      for (const cell of $caretCell()?.getParent()?.getChildren() ?? []) {
        if ($isTableCellNode(cell)) cell.toggleHeaderStyle(TableCellHeaderStates.ROW);
      }
    });
  }, [editor]);

  // Toggle the header state for the entire column containing the active cell
  const toggleHeaderColumn = useCallback(() => {
    editor.update(() => {
      const activeCell = $caretCell();
      if (!activeCell) return;
      const tableNode = $getTableNodeFromLexicalNodeOrThrow(activeCell);
      // The column is found on the table's grid rather than by counting
      // cells in the row: a merged cell earlier in a row shifts every cell
      // after it.
      const [map, cellMap] = $computeTableMapSkipCellCheck(tableNode, activeCell, null);
      const columnIndex = cellMap?.startColumn ?? -1;
      if (columnIndex < 0) return;
      const toggled = new Set<string>();
      for (const row of map) {
        const cell = row[columnIndex]?.cell;
        if (cell && !toggled.has(cell.getKey())) {
          toggled.add(cell.getKey());
          cell.toggleHeaderStyle(TableCellHeaderStates.COLUMN);
        }
      }
    });
  }, [editor]);

  const formatCells = useCallback(
    (patch: Partial<CellStyle>) => {
      editor.update(() => {
        for (const cell of $selectedCells()) $setCellStyle(cell, patch);
      });
    },
    [editor]
  );

  const borderCells = useCallback(
    (preset: BorderPreset, edge: BorderEdge) => {
      editor.update(() => $borderCells($selectedCells(), preset, edge));
    },
    [editor]
  );

  if (!position) {
    return null;
  }

  const style: CSSProperties = {
    position: "absolute",
    top: `${position.top}px`,
    left: `${position.left}px`,
    zIndex: 20,
  };

  const trigger =
    "inline-flex h-5 w-5 items-center justify-center rounded border bg-background text-muted-foreground shadow-sm outline-none hover:bg-accent";

  return (
    <div style={style} className="flex gap-1">
      <Popover>
        <PopoverTrigger className={trigger} aria-label={t("formatCells")}>
          <PaintBucket className="h-3 w-3" />
        </PopoverTrigger>
        {/* It opens over the page, so it sets the file's theme to draw the
            theme's colors in. */}
        <PopoverContent
          align="end"
          className="flex w-auto max-w-[18rem] flex-col gap-3 p-3"
          style={fileTheme ? themeVariables(fileTheme) : undefined}
        >
          <CellStyleGallery
            style={position.style}
            onChange={formatCells}
            onPreview={(patch) => previewCellStyle(editor, patch)}
          />
          <CellColorControls style={position.style} onChange={formatCells} />
          <CellAlignControls style={position.style} onChange={formatCells} />
          <FontSizePicker
            value={position.style.fontSize ?? 16}
            onChange={(fontSize) => formatCells({ fontSize })}
          />
          <CellBorderControls onBorder={borderCells} />
        </PopoverContent>
      </Popover>
      <DropdownMenu>
        <DropdownMenuTrigger className={trigger} aria-label={t("tableActions")}>
          <ChevronDown className="h-3 w-3" />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-52">
          <DropdownMenuItem onSelect={insertRowAbove}>
            <ArrowUpToLine className="h-4 w-4" />
            {t("insertRowAbove")}
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={insertRowBelow}>
            <ArrowDownToLine className="h-4 w-4" />
            {t("insertRowBelow")}
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={insertColumnLeft}>
            <ArrowLeftToLine className="h-4 w-4" />
            {t("insertColumnLeft")}
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={insertColumnRight}>
            <ArrowRightToLine className="h-4 w-4" />
            {t("insertColumnRight")}
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={deleteRow}>
            <Trash2 className="h-4 w-4" />
            {t("deleteRow")}
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={deleteColumn}>
            <Trash2 className="h-4 w-4" />
            {t("deleteColumn")}
          </DropdownMenuItem>
          {(position.canMerge || position.canUnmerge) && (
            <>
              <DropdownMenuSeparator />
              {position.canMerge && (
                <DropdownMenuItem onSelect={mergeCells}>
                  <Merge className="h-4 w-4" />
                  {t("mergeCells")}
                </DropdownMenuItem>
              )}
              {position.canUnmerge && (
                <DropdownMenuItem onSelect={unmergeCell}>
                  <Split className="h-4 w-4" />
                  {t("unmergeCells")}
                </DropdownMenuItem>
              )}
            </>
          )}
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={toggleHeaderRow}>
            <Heading className="h-4 w-4" />
            {t("toggleHeaderRow")}
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={toggleHeaderColumn}>
            <Heading className="h-4 w-4" />
            {t("toggleHeaderColumn")}
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={deleteTable} className="text-destructive">
            <Trash2 className="h-4 w-4" />
            {t("deleteTable")}
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}

export function TableActionMenuPlugin({
  anchorElem = null,
  readOnly = false,
}: {
  anchorElem: HTMLElement | null;
  readOnly?: boolean;
}): ReactPortal | null {
  if (!anchorElem || readOnly) {
    return null;
  }
  return createPortal(<TableActionMenuContainer anchorElem={anchorElem} />, anchorElem);
}
