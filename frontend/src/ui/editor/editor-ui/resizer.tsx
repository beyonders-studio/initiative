import { calculateZoomLevel } from "@lexical/utils";
import { $getNodeByKey, type LexicalEditor, type NodeKey } from "lexical";
import type * as React from "react";
import { type JSX, type ReactNode, useEffect, useRef, useState } from "react";

import { MoveSurface, OverPage } from "@/ui/editor/editor-ui/object-frame";
import { $snapsFor } from "@/ui/editor/layers";
import { $getFormat, turnCss } from "@/ui/editor/nodes/format-state";
import { type Snaps, showMarks, snapBox, snapCorner } from "@/ui/editor/page-grid";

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
 *  what else is on it and its grid (`snapBox`), unless Alt is held. A resize keeps its top left corner, or its
 *  right edge at the column's, whichever handle is dragged. */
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
    /** Where it is on the screen, and what it snaps to. */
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
      // A turned one's sides are not along the lines.
      positioning.box = element.getBoundingClientRect();
      positioning.snaps =
        wrap && !rotation ? editor.read(() => $snapsFor(editor, [nodeKey])) : null;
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
      const across = Math.floor(x * Math.cos(turn) + y * Math.sin(turn));
      const down = Math.floor(y * Math.cos(turn) - x * Math.sin(turn));
      let width = positioning.startWidth;
      let height = positioning.startHeight;
      const { box, fromRight } = positioning;
      const snaps = event.altKey ? null : positioning.snaps;
      /** The size it is to be, a side of it on what it meets: `side`'s, or,
       *  by a corner, whichever of them meets something. */
      const snapped = (wide: number, high: number, side: "width" | "height", corner = false) => {
        if (!box) return { width: wide, height: high };
        const at = {
          left: fromRight ? box.right - wide * zoom : box.left + wide * zoom,
          top: box.top + high * zoom,
        };
        let to = { ...at, wide: side === "width" };
        if (corner) to = snapCorner(snaps, at, true);
        else {
          const { left, top, marks } = snapBox(snaps, { ...at, width: 0, height: 0 });
          to = { left, top, wide: side === "width" };
          showMarks(marks.filter(({ width }) => (width === 0) === to.wide));
        }
        return to.wide
          ? { width: (fromRight ? box.right - to.left : to.left - box.left) / zoom, height: high }
          : {
              width: corner ? ((to.top - box.top) / zoom) * positioning.ratio : wide,
              height: (to.top - box.top) / zoom,
            };
      };
      if (isVertical && !isHorizontal) {
        const diff = positioning.direction & Direction.south ? down : -down;
        // Locked, the width the height gives stays inside the editor too.
        const most = lockAspect
          ? Math.min(maxHeightContainer, maxWidthContainer / positioning.ratio)
          : maxHeightContainer;
        height = clamp(snapped(width, height + diff, "height").height, minSize, most);
        if (lockAspect) width = height * positioning.ratio;
      } else {
        const diff = positioning.direction & Direction.east ? across : -across;
        const asked = width + diff;
        const to = isVertical
          ? snapped(asked, asked / positioning.ratio, "width", true)
          : snapped(asked, height, "width");
        width = clamp(to.width, minSize, maxWidthContainer);
        // A corner keeps its proportions.
        if (isVertical || lockAspect) height = width / positioning.ratio;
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
