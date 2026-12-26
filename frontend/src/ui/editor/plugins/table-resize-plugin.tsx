import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import {
  $getTableCellNodeRect,
  $getTableNodeFromLexicalNodeOrThrow,
  $isTableCellNode,
  $isTableRowNode,
} from "@lexical/table";
import { calculateZoomLevel } from "@lexical/utils";
import { $getNearestNodeFromDOMNode, registerEventListener } from "lexical";
import { type PointerEvent, type ReactPortal, useEffect, useState } from "react";
import { createPortal } from "react-dom";

import { $columnWidths, $setColumnWidth } from "@/ui/editor/extensions/table-commands-extension";
import { rowHeight } from "@/ui/editor/page-flow";
import { cn } from "@/ui/lib/utils";

/** How near a cell's right or bottom edge the pointer grabs it, in px. */
const GRAB = 4;
const MIN_ROW_HEIGHT = 24;

/** A cell's right edge (a column's) or bottom edge (a row's), as a line
 *  across the whole table, placed in the anchor's coordinates. */
interface Edge {
  cell: HTMLElement;
  axis: "column" | "row";
  left: number;
  top: number;
  length: number;
}

const sameEdge = (a: Edge | null, b: Edge | null) =>
  a === b ||
  (a !== null &&
    b !== null &&
    a.cell === b.cell &&
    a.axis === b.axis &&
    a.left === b.left &&
    a.top === b.top &&
    a.length === b.length);

/**
 * Resizes a document table's columns and rows by dragging their edges. A
 * width goes in the table's column widths and a height in its row, Lexical's
 * own fields, so a resize is saved and shared as any other edit is.
 */
export function TableResizePlugin({
  anchorElem,
}: {
  anchorElem: HTMLElement | null;
}): ReactPortal | null {
  const [editor] = useLexicalComposerContext();
  const [edge, setEdge] = useState<Edge | null>(null);
  const [drag, setDrag] = useState<{ from: number; by: number } | null>(null);

  useEffect(() => {
    if (!anchorElem) return;
    return editor.registerRootListener((root) => {
      if (!root) return;
      return registerEventListener(root, "pointermove", (event) => {
        const cell = (event.target as Element).closest("td, th");
        const table = cell?.closest("table");
        if (!(cell instanceof HTMLElement) || !table) return setEdge(null);
        const at = cell.getBoundingClientRect();
        const whole = table.getBoundingClientRect();
        const anchor = anchorElem.getBoundingClientRect();
        const next: Edge | null =
          at.right - event.clientX <= GRAB
            ? {
                cell,
                axis: "column",
                left: at.right - anchor.left,
                top: whole.top - anchor.top,
                length: whole.height,
              }
            : at.bottom - event.clientY <= GRAB
              ? {
                  cell,
                  axis: "row",
                  left: whole.left - anchor.left,
                  top: at.bottom - anchor.top,
                  length: whole.width,
                }
              : null;
        setEdge((prev) => (sameEdge(prev, next) ? prev : next));
      });
    });
  }, [editor, anchorElem]);

  if (!anchorElem || !edge) return null;
  const column = edge.axis === "column";
  const at = (event: PointerEvent) => (column ? event.clientX : event.clientY);

  const resize = (dragged: number) =>
    editor.update(() => {
      // Dragged in px of the screen, and kept in px of the page.
      const by = dragged / calculateZoomLevel(edge.cell, true);
      const cell = $getNearestNodeFromDOMNode(edge.cell);
      const rect = $isTableCellNode(cell) ? $getTableCellNodeRect(cell) : null;
      if (!$isTableCellNode(cell) || !rect) return;
      const table = $getTableNodeFromLexicalNodeOrThrow(cell);
      if (column) {
        // A table first resized is measured as it is drawn, so only the
        // dragged column moves.
        const index = rect.columnIndex + rect.colSpan - 1;
        const width = $columnWidths(editor, table)[index] ?? 0;
        $setColumnWidth(editor, table, index, index, width + by);
      } else {
        const row = table.getChildAtIndex(rect.rowIndex + rect.rowSpan - 1);
        if (!$isTableRowNode(row)) return;
        const element = editor.getElementByKey(row.getKey());
        const height = element ? rowHeight(element) : 0;
        row.setHeight(Math.max(MIN_ROW_HEIGHT, Math.round(height + by)));
      }
    });

  return createPortal(
    <div
      // A line on the edge, which follows the pointer to where it will land.
      className={cn(
        "absolute z-10 touch-none before:absolute before:bg-primary",
        column
          ? "w-2 -translate-x-1/2 cursor-col-resize before:inset-y-0 before:left-1/2 before:w-px"
          : "h-2 -translate-y-1/2 cursor-row-resize before:inset-x-0 before:top-1/2 before:h-px"
      )}
      style={
        column
          ? { left: edge.left + (drag?.by ?? 0), top: edge.top, height: edge.length }
          : { left: edge.left, top: edge.top + (drag?.by ?? 0), width: edge.length }
      }
      onPointerDown={(event) => {
        event.preventDefault();
        event.currentTarget.setPointerCapture(event.pointerId);
        setDrag({ from: at(event), by: 0 });
      }}
      onPointerMove={(event) => {
        if (drag) setDrag({ ...drag, by: at(event) - drag.from });
      }}
      onPointerUp={() => {
        if (drag?.by) resize(drag.by);
        setDrag(null);
        setEdge(null);
      }}
      onPointerCancel={() => setDrag(null)}
      onPointerLeave={() => {
        if (!drag) setEdge(null);
      }}
    />,
    anchorElem
  );
}
