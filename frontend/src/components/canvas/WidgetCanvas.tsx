/**
 * The canvas widgets are arranged on: the home page's and every dashboard's.
 *
 * Wide, it is a twelve-column grid, each widget carrying its own `{x, y, w, h}`,
 * dragged by its handle and resized while it is being arranged. Narrow, the
 * same widgets stack in reading order: a grid you have to drag on is no way to
 * arrange a phone. Which one is decided from the canvas's own width, the same
 * measurement the grid lays itself out by, and nothing is drawn until it is
 * known, so a widget never mounts in one only to move to the other.
 *
 * A widget folded on the grid is one row high, and the widgets under it move up
 * into the space while it stays folded; its own place is kept, so unfolding it
 * puts everything back.
 *
 * A tile marks the part of itself that drags with `data-canvas-handle`, and the
 * buttons inside that part with `data-canvas-cancel`, so pressing one is a click.
 */

import { type ReactNode, useState } from "react";
import GridLayout, { type Layout, useContainerWidth, verticalCompactor } from "react-grid-layout";

import { GRID_COLUMNS, readingOrder, type WidgetGrid } from "@/lib/widgets/definition";
import { WIDGET_GAP, WIDGET_ROW_HEIGHT, widgetHeight } from "@/lib/widgets/size";
import { atLeast, classForWidth } from "@/ui/lib/useWidthClass";
import { cn } from "@/ui/lib/utils";

// v2 folds the resize-handle styles into its own stylesheet; the separate
// react-resizable CSS the v1 docs pair this with no longer exists.
import "react-grid-layout/css/styles.css";

// Between widgets, across and down; the stack keeps it (`space-y-4`).
const MARGIN: [number, number] = [WIDGET_GAP, WIDGET_GAP];
// The grid fills the surface edge to edge, so cell (0,0) sits on the surface's
// origin, which is what lets the dot grid line up with real cells.
const NO_PADDING: [number, number] = [0, 0];

export interface WidgetCanvasProps<W extends { id: string; grid: WidgetGrid }> {
  widgets: readonly W[];
  /** Dragged and resized on the grid, over a dot per cell. Otherwise every
   *  widget stays where it is and nothing is reported. */
  arranging: boolean;
  /** The smallest a widget may be resized to, in cells. */
  minimum: (widget: W) => { minW: number; minH: number };
  /** Stacked, each widget keeps the height it was placed at, for widgets that
   *  fill their box (a chart) rather than grow to what they hold. */
  keepHeight?: boolean;
  /** Folded to its title row. Not while arranging, where it shows at the size
   *  it is being given. */
  folded?: (widget: W) => boolean;
  /** Drawn in place of the widgets: while they load, or when there are none. */
  placeholder?: ReactNode;
  /** The arrangement moved: every widget's place, by id. Not called when the
   *  grid settles where the widgets already are. */
  onArrange: (placed: Layout) => void;
  /** One widget's tile. Stacked, it is told whether it is first or last, for
   *  moving it up and down. */
  renderWidget: (widget: W, stacked?: { first: boolean; last: boolean }) => ReactNode;
}

export function WidgetCanvas<W extends { id: string; grid: WidgetGrid }>({
  widgets,
  arranging,
  minimum,
  keepHeight = false,
  folded,
  placeholder,
  onArrange,
  renderWidget,
}: WidgetCanvasProps<W>) {
  const [dragging, setDragging] = useState(false);
  const { width, mounted, containerRef } = useContainerWidth({ measureBeforeMount: true });
  // Room for two widgets side by side; narrower, they stack.
  const wide = atLeast(classForWidth(width), "md");

  // The grid reports a layout when it mounts as well as on every settle, so
  // only a place that differs from the widget's own is a move.
  const handleLayoutChange = (placed: Layout) => {
    if (!arranging) return;
    const moved = placed.some((item) => {
      const grid = widgets.find((widget) => widget.id === item.i)?.grid;
      return (
        !grid || grid.x !== item.x || grid.y !== item.y || grid.w !== item.w || grid.h !== item.h
      );
    });
    if (moved) onArrange(placed);
  };

  // A dot per cell, in the gutters, while there is arranging to do: to anyone
  // else it would be texture promising an interaction they don't have.
  const showGrid = mounted && arranging && wide;
  const cellWidth = (width - WIDGET_GAP * (GRID_COLUMNS - 1)) / GRID_COLUMNS;
  const dotGrid = {
    backgroundImage: "radial-gradient(circle, currentColor 1px, transparent 1px)",
    backgroundSize: `${cellWidth + WIDGET_GAP}px ${WIDGET_ROW_HEIGHT + WIDGET_GAP}px`,
    backgroundPosition: `${-(cellWidth + WIDGET_GAP) / 2 - WIDGET_GAP / 2}px ${-(WIDGET_ROW_HEIGHT + WIDGET_GAP) / 2 - WIDGET_GAP / 2}px`,
  };

  return (
    <div
      ref={containerRef}
      // The minimum height keeps a canvas with one widget on it, or none,
      // looking like a canvas.
      className={cn(
        "relative min-h-64 w-full rounded-lg transition-colors",
        showGrid && (dragging ? "text-muted-foreground/60" : "text-muted-foreground/30")
      )}
      style={showGrid ? dotGrid : undefined}
    >
      {placeholder ??
        (!mounted ? null : wide ? (
          <GridLayout
            width={width}
            // Nothing is static: with dragging and resizing off, the grid still
            // compacts, which is what closes the space under a folded widget.
            layout={widgets.map((widget) => {
              const { minW, minH } = minimum(widget);
              const h = !arranging && folded?.(widget) ? 1 : widget.grid.h;
              return { i: widget.id, ...widget.grid, h, minW, minH };
            })}
            className={cn(dragging && "select-none")}
            gridConfig={{
              cols: GRID_COLUMNS,
              rowHeight: WIDGET_ROW_HEIGHT,
              margin: MARGIN,
              containerPadding: NO_PADDING,
            }}
            dragConfig={{
              enabled: arranging,
              handle: "[data-canvas-handle]",
              cancel: "[data-canvas-cancel]",
            }}
            resizeConfig={{ enabled: arranging }}
            // Widgets settle upward into free space and never overlap.
            compactor={verticalCompactor}
            onDragStart={() => setDragging(true)}
            onDragStop={() => setDragging(false)}
            onResizeStart={() => setDragging(true)}
            onResizeStop={() => setDragging(false)}
            onLayoutChange={handleLayoutChange}
          >
            {widgets.map((widget) => (
              <div key={widget.id}>{renderWidget(widget)}</div>
            ))}
          </GridLayout>
        ) : (
          <ol className="space-y-4">
            {readingOrder(widgets).map((widget, index, all) => (
              <li
                key={widget.id}
                style={keepHeight ? { height: widgetHeight(widget.grid.h) } : undefined}
              >
                {renderWidget(widget, { first: index === 0, last: index === all.length - 1 })}
              </li>
            ))}
          </ol>
        ))}
    </div>
  );
}
