import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { ChevronDown, PaintBucket } from "lucide-react";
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
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from "@/ui/dropdown-menu";
import {
  $borderCells,
  $getCellStyle,
  $setCellStyle,
  previewCellStyle,
} from "@/ui/editor/extensions/table-cell-format-extension";
import { actionGroups } from "@/ui/editor/plugins/toolbar/action-menu";
import { useTableActions } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { FontSizePicker } from "@/ui/font-size-picker";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";
import { Separator } from "@/ui/separator";
import { $selectedCells } from "@/ui/table-editing";
import { themeVariables, useFileTheme } from "@/ui/theme";

interface MenuPosition {
  top: number;
  left: number;
  /** The format of the cell the selection starts in. */
  style: CellStyle;
}

function TableActionMenuContainer({
  anchorElem,
  formats,
}: {
  anchorElem: HTMLElement;
  formats: boolean;
}) {
  const { t } = useTranslation(["editor", "ui"]);
  const [editor] = useLexicalComposerContext();
  const fileTheme = useFileTheme();
  const [position, setPosition] = useState<MenuPosition | null>(null);
  const table = useTableActions();

  // Find the active table cell from the selection; only compute DOM position
  // when the cursor is actually inside a table to avoid unnecessary layout reads.
  const updatePosition = useCallback(() => {
    let cellKey: string | null = null;
    let style: CellStyle = {};

    editor.getEditorState().read(() => {
      const cells = $selectedCells();
      const [first] = cells;
      if (!first) return;
      cellKey = first.getKey();
      style = $getCellStyle(first);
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
      left: cellRect.right - anchorRect.left - (formats ? 48 : 24),
      style,
    });
  }, [editor, anchorElem, formats]);

  useEffect(() => {
    updatePosition();
    const unregister = editor.registerUpdateListener(() => updatePosition());
    anchorElem.addEventListener("scroll", updatePosition, true);
    return () => {
      unregister();
      anchorElem.removeEventListener("scroll", updatePosition, true);
    };
  }, [editor, updatePosition, anchorElem]);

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

  if (!position || !table) {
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
      {formats ? (
        <Popover>
          <PopoverTrigger className={trigger} aria-label={t("formatCells")}>
            <PaintBucket className="h-3 w-3" />
          </PopoverTrigger>
          {/* It opens over the page, so it sets the file's theme to draw the
              theme's colors in. */}
          <PopoverContent
            align="end"
            className="flex w-auto flex-col gap-2 p-3"
            style={fileTheme ? themeVariables(fileTheme) : undefined}
          >
            <div className="flex items-center justify-between">
              <CellStyleGallery
                style={position.style}
                onChange={formatCells}
                onPreview={(patch) => previewCellStyle(editor, patch)}
              />
              <FontSizePicker
                value={position.style.fontSize ?? 16}
                onChange={(fontSize) => formatCells({ fontSize })}
              />
              <CellColorControls style={position.style} onChange={formatCells} />
            </div>
            <CellAlignControls style={position.style} onChange={formatCells} />
            <Separator />
            <p className="text-muted-foreground text-xs">{t("ui:cellFormat.borders")}</p>
            <CellBorderControls onBorder={borderCells} />
          </PopoverContent>
        </Popover>
      ) : null}
      <DropdownMenu>
        <DropdownMenuTrigger className={trigger} aria-label={t("tableActions")}>
          <ChevronDown className="h-3 w-3" />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-56">
          {actionGroups(table)}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}

/** The controls at the corner of the cell the selection starts in: the
 *  table's commands, and how its cells look where `formats`, which a document
 *  has in its ribbon. */
export function TableActionMenuPlugin({
  anchorElem,
  formats,
}: {
  anchorElem: HTMLElement | null;
  formats: boolean;
}): ReactPortal | null {
  return (
    anchorElem &&
    createPortal(<TableActionMenuContainer anchorElem={anchorElem} formats={formats} />, anchorElem)
  );
}
