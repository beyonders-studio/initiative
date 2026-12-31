import { calculateZoomLevel } from "@lexical/utils";
import { $getNodeByKey, type LexicalEditor, type NodeKey } from "lexical";
import type * as React from "react";
import { type JSX, type ReactNode, useEffect, useRef, useState } from "react";

import { MoveSurface, OverPage } from "@/ui/editor/editor-ui/object-frame";
import { $snapsFor } from "@/ui/editor/layers";
import { $getFormat, turnCss } from "@/ui/editor/nodes/format-state";
import { type Snaps, showMarks, snapBox, snapCorner, turnedBox } from "@/ui/editor/page-grid";

function clamp(value: number, min: number, max: number) {
  return Math.min(Math.max(value, min), max);
}

const Direction = {
  east: 1 << 0,
  north: 1 << 3,
  south: 1 << 1,
  west: 1 << 2,
};

/** Whether a picture or a shape is being resized. It stays so a moment past
 *  the end, so the click that ends the drag does not land on what is shown
 *  again then. */
export function useResizing() {
  const [isResizing, setIsResizing] = useState(false);
  const ending = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(ending.current), []);
  return {
    isResizing,
    startResizing: () => {
      clearTimeout(ending.current);
      setIsResizing(true);
    },
    endResizing: () => {
      ending.current = setTimeout(() => setIsResizing(false), 200);
    },
  };
}

/** The eight handles that resize what `elementRef` holds while it is
 *  selected: a corner keeps its proportions, a side moves one edge, or keeps
 *  them too where `lockAspect` says. Never smaller than `minSize` px, nor
 *  wider than the editor. With `onRotate`, a ninth above turns it.
 *
 *  Drawn over the page (`OverPage`), with `turned` in its frame and
 *  `children` under it whichever way it is turned.
 *
 *  The edge that moves as any out of the line is resized snaps to its page,
 *  what else is on it and its grid (`snapBox`), unless Alt is held. Turned,
 *  that is the edge of the box around it that the side dragged faces. A
 *  resize keeps its top left corner, or its right edge at the column's,
 *  whichever handle is dragged. */
export function Resizer({
  onResizeStart,
  onResizeEnd,
  elementRef,
  editor,
  nodeKey,
  minSize,
  lockAspect = false,
  rotation = 0,
  onRotate,
  onDoubleClick,
  turned,
  children,
}: {
  editor: LexicalEditor;
  nodeKey: NodeKey;
  elementRef: { current: null | HTMLElement };
  onResizeEnd: (width: number, height: number) => void;
  onResizeStart: () => void;
  minSize: number;
  lockAspect?: boolean;
  /** How far it is turned, clockwise in degrees: a handle is dragged along
   *  its turned side. */
  rotation?: number;
  /** Told each angle as the turning handle is dragged, in whole degrees or,
   *  with Shift, steps of 15°; `done` with the last. */
  onRotate?: (rotation: number, done: boolean) => void;
  onDoubleClick?: () => void;
  turned?: ReactNode;
  children?: ReactNode;
}): JSX.Element {
  const controlWrapperRef = useRef<HTMLDivElement>(null);
  const userSelect = useRef({
    priority: "",
    value: "default",
  });
  const positioningRef = useRef<{
    currentHeight: number;
    currentWidth: number;
    direction: number;
    isResizing: boolean;
    ratio: number;
    startHeight: number;
    startWidth: number;
    startX: number;
    startY: number;
    /** Where it is on the screen, not turned, and what it snaps to. */
    box: DOMRect | null;
    snaps: Snaps | null;
    /** Whether its right side stays where it is, at the column's edge. */
    fromRight: boolean;
  }>({
    currentHeight: 0,
    currentWidth: 0,
    direction: 0,
    isResizing: false,
    ratio: 0,
    startHeight: 0,
    startWidth: 0,
    startX: 0,
    startY: 0,
    box: null,
    snaps: null,
    fromRight: false,
  });
  const editorRootElement = editor.getRootElement();
  // Nothing resized overflows the editor.
  const maxWidthContainer = editorRootElement !== null ? editorRootElement.offsetWidth - 20 : 100;
  const maxHeightContainer = editorRootElement !== null ? editorRootElement.offsetHeight - 20 : 100;

  const setStartCursor = (direction: number) => {
    const ew = direction === Direction.east || direction === Direction.west;
    const ns = direction === Direction.north || direction === Direction.south;
    const nwse =
      (direction & Direction.north && direction & Direction.west) ||
      (direction & Direction.south && direction & Direction.east);

    const cursorDir = ew ? "ew" : ns ? "ns" : nwse ? "nwse" : "nesw";

    if (editorRootElement !== null) {
      editorRootElement.style.setProperty("cursor", `${cursorDir}-resize`, "important");
    }
    if (document.body !== null) {
      document.body.style.setProperty("cursor", `${cursorDir}-resize`, "important");
      userSelect.current.value = document.body.style.getPropertyValue("-webkit-user-select");
      userSelect.current.priority = document.body.style.getPropertyPriority("-webkit-user-select");
      document.body.style.setProperty("-webkit-user-select", `none`, "important");
    }
  };

  const setEndCursor = () => {
    if (editorRootElement !== null) {
      editorRootElement.style.setProperty("cursor", "text");
    }
    if (document.body !== null) {
      document.body.style.setProperty("cursor", "default");
      document.body.style.setProperty(
        "-webkit-user-select",
        userSelect.current.value,
        userSelect.current.priority
      );
    }
  };

  const handlePointerDown = (event: React.PointerEvent<HTMLDivElement>, direction: number) => {
    if (!editor.isEditable()) {
      return;
    }

    const element = elementRef.current;
    const controlWrapper = controlWrapperRef.current;

    if (element !== null && controlWrapper !== null) {
      event.preventDefault();
      // Its own size: a turned box's bounds are wider.
      const { offsetWidth: width, offsetHeight: height } = element;
      const zoom = calculateZoomLevel(element, true);
      const positioning = positioningRef.current;
      positioning.startWidth = width;
      positioning.startHeight = height;
      positioning.ratio = width / height;
      positioning.currentWidth = width;
      positioning.currentHeight = height;
      positioning.startX = event.clientX / zoom;
      positioning.startY = event.clientY / zoom;
      positioning.isResizing = true;
      positioning.direction = direction;
      const wrap = editor.getEditorState().read(() => {
        const node = $getNodeByKey(nodeKey);
        return node && $getFormat(node).wrap;
      });
      const box = element.getBoundingClientRect();
      // Turned about its middle, which stays where it is.
      positioning.box = rotation
        ? new DOMRect(
            box.left + (box.width - width * zoom) / 2,
            box.top + (box.height - height * zoom) / 2,
            width * zoom,
            height * zoom
          )
        : box;
      positioning.snaps = wrap ? editor.read(() => $snapsFor(editor, [nodeKey])) : null;
      positioning.fromRight = wrap?.mode === "right";

      setStartCursor(direction);
      onResizeStart();

      controlWrapper.classList.add("touch-action-none");
      element.style.height = `${height}px`;
      element.style.width = `${width}px`;

      document.addEventListener("pointermove", handlePointerMove);
      document.addEventListener("pointerup", handlePointerUp);
    }
  };
  const handlePointerMove = (event: PointerEvent) => {
    const element = elementRef.current;
    const positioning = positioningRef.current;

    const isHorizontal = positioning.direction & (Direction.east | Direction.west);
    const isVertical = positioning.direction & (Direction.south | Direction.north);

    if (element !== null && positioning.isResizing) {
      const zoom = calculateZoomLevel(element, true);
      // How far it is dragged, along its own sides.
      const turn = (rotation * Math.PI) / 180;
      const x = event.clientX / zoom - positioning.startX;
      const y = event.clientY / zoom - positioning.startY;
      const [cos, sin] = [Math.cos(turn), Math.sin(turn)];
      const across = Math.floor(x * cos + y * sin);
      const down = Math.floor(y * cos - x * sin);
      let width = positioning.startWidth;
      let height = positioning.startHeight;
      const { box, fromRight } = positioning;
      const snaps = event.altKey ? null : positioning.snaps;
      const corner = Boolean(isHorizontal && isVertical);
      const inProportion = corner || lockAspect;
      const byWidth = Boolean(isHorizontal);
      /** Its width and height, as the one that is dragged is `size`. */
      const sized = (size: number): [number, number] =>
        byWidth
          ? [size, inProportion ? size / positioning.ratio : height]
          : [inProportion ? size * positioning.ratio : width, size];
      // Which way the side dragged faces, once it is turned.
      const facing = positioning.direction & (Direction.east | Direction.south) ? sin : -sin;
      /** The edges that move, of the box around it at that size: in
       *  proportion, always those away from the corner that stays, as the
       *  others hardly move. */
      const edges = (size: number) => {
        const [wide, high] = sized(size).map((side) => side * zoom);
        const { left, top } = box ?? { left: 0, top: 0 };
        const around = turnedBox(
          { left: fromRight && box ? box.right - wide : left, top, width: wide, height: high },
          rotation
        );
        const toLeft = byWidth || inProportion ? fromRight : facing > 0;
        const toTop = byWidth && !inProportion && facing < 0;
        return {
          left: toLeft ? around.left : around.right,
          top: toTop ? around.top : around.bottom,
        };
      };
      /** The size it is to be, an edge of it on what it meets: the one the
       *  side dragged faces, or, by a corner, whichever meets something. */
      const snapped = (size: number) => {
        // As small as it goes, nothing holds it larger; and dragged past its
        // other side, a box has no edges to measure.
        if (size < minSize) {
          showMarks([]);
          return minSize;
        }
        // Past the column's side it is put back, and its edges with it.
        const wide = sized(size)[0] * zoom;
        const room =
          snaps &&
          box &&
          (fromRight ? box.right - snaps.column.left : snaps.column.right - box.left);
        const to = rotation && room !== null && wide > room + 1 ? null : snaps;
        const at = edges(size);
        let met = { ...at, wide: byWidth === Math.abs(cos) >= Math.abs(sin) };
        if (corner) met = snapCorner(to, at, true);
        else {
          const { left, top, marks } = snapBox(to, { ...at, width: 0, height: 0 });
          met = { ...met, left, top };
          showMarks(marks.filter(({ width }) => (width === 0) === met.wide));
        }
        // Turned, an edge moves less than the side does.
        const next = edges(size + 1);
        const side = met.wide ? "left" : "top";
        return size + (met[side] - at[side]) / (next[side] - at[side]);
      };
      if (byWidth) {
        const diff = positioning.direction & Direction.east ? across : -across;
        [width, height] = sized(clamp(snapped(width + diff), minSize, maxWidthContainer));
      } else {
        const diff = positioning.direction & Direction.south ? down : -down;
        // Locked, the width the height gives stays inside the editor too.
        const most = lockAspect
          ? Math.min(maxHeightContainer, maxWidthContainer / positioning.ratio)
          : maxHeightContainer;
        [width, height] = sized(clamp(snapped(height + diff), minSize, most));
      }
      element.style.width = `${width}px`;
      element.style.height = `${height}px`;
      // What is kept free beside it follows its width.
      element.closest<HTMLElement>("[data-wrap]")?.style.setProperty("--wrap-width", `${width}px`);
      positioning.currentHeight = height;
      positioning.currentWidth = width;
    }
  };
  const handlePointerUp = () => {
    const element = elementRef.current;
    const positioning = positioningRef.current;
    const controlWrapper = controlWrapperRef.current;
    if (element !== null && controlWrapper !== null && positioning.isResizing) {
      const width = positioning.currentWidth;
      const height = positioning.currentHeight;
      positioning.startWidth = 0;
      positioning.startHeight = 0;
      positioning.ratio = 0;
      positioning.startX = 0;
      positioning.startY = 0;
      positioning.currentWidth = 0;
      positioning.currentHeight = 0;
      positioning.isResizing = false;

      controlWrapper.classList.remove("touch-action-none");
      showMarks([]);

      setEndCursor();
      onResizeEnd(width, height);

      document.removeEventListener("pointermove", handlePointerMove);
      document.removeEventListener("pointerup", handlePointerUp);
    }
  };
  const handleTurnDown = (event: React.PointerEvent<HTMLDivElement>) => {
    const element = elementRef.current;
    if (!editor.isEditable() || element === null || !onRotate) return;
    event.preventDefault();
    // Turned about its middle, which turning leaves where it is.
    const box = element.getBoundingClientRect();
    const middle = { x: box.left + box.width / 2, y: box.top + box.height / 2 };
    let angle = rotation;
    const onMove = (move: PointerEvent) => {
      // The handle is above the middle: there, it is not turned.
      const degrees =
        (Math.atan2(move.clientY - middle.y, move.clientX - middle.x) * 180) / Math.PI + 90;
      const step = move.shiftKey ? 15 : 1;
      angle = (((Math.round(degrees / step) * step) % 360) + 360) % 360;
      onRotate(angle, false);
    };
    const onUp = () => {
      document.removeEventListener("pointermove", onMove);
      document.removeEventListener("pointerup", onUp);
      onRotate(angle, true);
    };
    document.addEventListener("pointermove", onMove);
    document.addEventListener("pointerup", onUp);
  };

  return (
    <OverPage editor={editor} keys={[nodeKey]}>
      <div
        ref={controlWrapperRef}
        className="absolute inset-0 *:pointer-events-auto"
        style={{ transform: turnCss(rotation) }}
      >
        <MoveSurface
          editor={editor}
          className="outline-2 outline-primary outline-offset-2"
          onDoubleClick={onDoubleClick}
        />
        {onRotate ? (
          <div
            className="absolute -top-8 left-1/2 size-3 -translate-x-1/2 cursor-grab rounded-full border-2 border-primary bg-background"
            onPointerDown={handleTurnDown}
          />
        ) : null}
        <div
          className="absolute -top-2.5 left-1/2 h-2 w-2 -translate-x-1/2 cursor-ns-resize bg-primary"
          onPointerDown={(event) => {
            handlePointerDown(event, Direction.north);
          }}
        />
        <div
          className="absolute -top-2.5 -right-2.5 h-2 w-2 cursor-nesw-resize bg-primary"
          onPointerDown={(event) => {
            handlePointerDown(event, Direction.north | Direction.east);
          }}
        />
        <div
          className="absolute top-1/2 -right-2.5 h-2 w-2 -translate-y-1/2 cursor-ew-resize bg-primary"
          onPointerDown={(event) => {
            handlePointerDown(event, Direction.east);
          }}
        />
        <div
          className="absolute -right-2.5 -bottom-2.5 h-2 w-2 cursor-nwse-resize bg-primary"
          onPointerDown={(event) => {
            handlePointerDown(event, Direction.south | Direction.east);
          }}
        />
        <div
          className="absolute -bottom-2.5 left-1/2 h-2 w-2 -translate-x-1/2 cursor-ns-resize bg-primary"
          onPointerDown={(event) => {
            handlePointerDown(event, Direction.south);
          }}
        />
        <div
          className="absolute -bottom-2.5 -left-2.5 h-2 w-2 cursor-nesw-resize bg-primary"
          onPointerDown={(event) => {
            handlePointerDown(event, Direction.south | Direction.west);
          }}
        />
        <div
          className="absolute top-1/2 -left-2.5 h-2 w-2 -translate-y-1/2 cursor-ew-resize bg-primary"
          onPointerDown={(event) => {
            handlePointerDown(event, Direction.west);
          }}
        />
        <div
          className="absolute -top-2.5 -left-2.5 h-2 w-2 cursor-nwse-resize bg-primary"
          onPointerDown={(event) => {
            handlePointerDown(event, Direction.north | Direction.west);
          }}
        />
        {turned}
      </div>
      {children}
    </OverPage>
  );
}
