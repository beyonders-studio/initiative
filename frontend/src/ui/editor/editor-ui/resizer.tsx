import { calculateZoomLevel, IS_APPLE } from "@lexical/utils";
import {
  $createNodeSelection,
  $createRangeSelection,
  $getNearestNodeFromDOMNode,
  $getNodeByKey,
  $getSelection,
  $isElementNode,
  $isNodeSelection,
  $isRootOrShadowRoot,
  $isTextNode,
  $setSelection,
  COMMAND_PRIORITY_LOW,
  KEY_DOWN_COMMAND,
  type LexicalEditor,
  type LexicalNode,
  type NodeKey,
} from "lexical";
import type * as React from "react";
import { type JSX, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { $getFormat, $setFormat, fromColumn, type Wrap } from "@/ui/editor/nodes/format-state";
import { type Grid, gridsUnder, snapToGrid } from "@/ui/editor/page-grid";

function clamp(value: number, min: number, max: number) {
  return Math.min(Math.max(value, min), max);
}

/** How far a press goes before it is a move, in px. */
const MOVE_FROM = 4;

/** The blocks text wraps in, as the page's CSS names them. */
const TEXT_BLOCKS = ["P", "H1", "H2", "H3", "H4", "H5", "H6"];

const isTextBlock = (element: Element) =>
  TEXT_BLOCKS.includes(element.tagName) &&
  element.parentElement?.classList.contains("ContentEditable__root") === true;

/** Whether a press was on `element`, or, where it is behind the text, on the
 *  paragraph or heading over it. */
export const pressedOn = (event: MouseEvent, element: Element | null): boolean => {
  const target = event.target;
  if (!element || !(target instanceof Element)) return false;
  return (
    element.contains(target) ||
    (isTextBlock(target) &&
      document.elementsFromPoint(event.clientX, event.clientY).includes(element))
  );
};

/** The paragraph or heading at the top level at height `y`, else the nearest
 *  above it, else the first: where a picture or a shape out of the text's
 *  line is moved to. */
const blockAt = (root: HTMLElement, y: number): HTMLElement | null => {
  let found: HTMLElement | null = null;
  for (const child of root.children) {
    if (!(child instanceof HTMLElement) || !isTextBlock(child)) continue;
    if (found && child.getBoundingClientRect().top > y) break;
    found = child;
  }
  return found;
};

/** The caret's place at a point on the page. */
const caretAt = (x: number, y: number): Range | null => {
  const position = document.caretPositionFromPoint?.(x, y);
  if (!position) return document.caretRangeFromPoint?.(x, y) ?? null;
  const range = document.createRange();
  range.setStart(position.offsetNode, position.offset);
  return range;
};

/** Move `node` to where `range` is in the text, splitting the words there;
 *  false where that is where it already is, or no place it can go. */
function $moveInLine(node: LexicalNode, range: Range): boolean {
  const selection = $createRangeSelection();
  selection.applyDOMRange(range);
  const { offset } = selection.anchor;
  const anchor = selection.anchor.getNode();
  let at: LexicalNode;
  let after = false;
  if ($isTextNode(anchor)) {
    at = offset > 0 && offset < anchor.getTextContentSize() ? anchor.splitText(offset)[0] : anchor;
    after = offset > 0;
  } else if ($isElementNode(anchor) && !$isRootOrShadowRoot(anchor)) {
    const child = anchor.getChildAtIndex(offset);
    const last = anchor.getLastChild();
    if (!child && !last) {
      anchor.append(node);
      return true;
    }
    after = !child;
    at = child ?? (last as LexicalNode);
  } else {
    return false;
  }
  const beside = after ? at.getNextSibling() : at.getPreviousSibling();
  if (at.is(node) || beside?.is(node)) return false;
  if (after) at.insertAfter(node);
  else at.insertBefore(node);
  return true;
}

/** Ctrl or ⌘ with an arrow moves what is behind or in front of the text. */
const NUDGES: Record<string, [number, number]> = {
  ArrowLeft: [-1, 0],
  ArrowRight: [1, 0],
  ArrowUp: [0, -1],
  ArrowDown: [0, 1],
};

const Direction = {
  east: 1 << 0,
  north: 1 << 3,
  south: 1 << 1,
  west: 1 << 2,
};

/** The eight handles that resize what `elementRef` holds while it is
 *  selected: a corner keeps its proportions, a side moves one edge, or keeps
 *  them too where `lockAspect` says. Never smaller than `minSize` px, nor
 *  wider than the editor. With `onRotate`, a ninth above turns it.
 *
 *  Pressed and dragged, the picture or shape it frames (`nodeKey`) moves,
 *  drawn on this screen only until it is let go, then moved in one step to
 *  undo, keeping everything it holds. In line, it goes where the caret is
 *  under the pointer; at an edge, to the start of the paragraph or heading
 *  there, on that side of the column; behind or in front of the text, where
 *  it was dropped, from the paragraph or heading under its top edge. A peer
 *  changing it meanwhile ends the drag.
 *
 *  Over a page grid, the corner of one moved behind or in front of the text
 *  snaps to it, and so does the edge that moves as any out of the line is
 *  resized, unless Alt is held. A resize keeps its top left corner, or its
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
    /** Where it is on the screen, and the grids it snaps to. */
    box: DOMRect | null;
    grids: Grid[];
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
    grids: [],
    fromRight: false,
  });
  // Where a move in line or at an edge would put it, on the page.
  const [caret, setCaret] = useState<{ left: number; top: number; height: number } | null>(null);

  useEffect(() => {
    const element = elementRef.current;
    const root = editor.getRootElement();
    if (!element || !root) return;
    let stop: (() => void) | null = null;

    const onDown = (down: PointerEvent) => {
      const own = editor.getElementByKey(nodeKey);
      if (down.button !== 0 || !editor.isEditable() || !own) return;
      down.preventDefault();
      const [start, wrap] = editor.getEditorState().read((): [LexicalNode | null, Wrap | null] => {
        const node = $getNodeByKey(nodeKey);
        return [node, node && $getFormat(node).wrap];
      });
      const from = own.getBoundingClientRect();
      // The pointer moves in px of the screen, and it in px of the page.
      const zoom = calculateZoomLevel(own, true);
      let moved = false;
      const free = wrap && "x" in wrap;
      const grids = free ? gridsUnder(root) : [];
      /** How far it goes with the pointer, or to the grid. */
      const by = (move: PointerEvent): [number, number] => {
        const to = [
          from.left + move.clientX - down.clientX,
          from.top + move.clientY - down.clientY,
        ];
        const { x, y } = snapToGrid(move.altKey ? [] : grids, to[0], to[1]);
        return [x - from.left, y - from.top];
      };

      const where = (move: PointerEvent) => {
        if (wrap && "x" in wrap) return null;
        if (wrap) {
          const block = blockAt(root, move.clientY);
          const box = block?.getBoundingClientRect();
          const column = root.getBoundingClientRect();
          return box
            ? {
                left: move.clientX < column.left + column.width / 2 ? box.left : box.right,
                top: box.top,
                height: Math.min(box.height, 24),
              }
            : null;
        }
        const range = caretAt(move.clientX, move.clientY);
        const box = range?.getClientRects()[0];
        return box ? { left: box.left, top: box.top, height: box.height } : null;
      };
      const onMove = (move: PointerEvent) => {
        const [dx, dy] = by(move);
        const pressed = Math.hypot(move.clientX - down.clientX, move.clientY - down.clientY);
        if (!moved && pressed < MOVE_FROM) return;
        moved = true;
        // Out of the pointer's way, so what is under it can be found, and
        // see-through, so the caret under it shows.
        own.style.pointerEvents = "none";
        own.style.opacity = "0.6";
        own.style.translate = `${dx / zoom}px ${dy / zoom}px`;
        setCaret(where(move));
      };
      const onUp = (up: PointerEvent) => {
        end();
        if (!moved) return;
        // The click that ends a drag would put the caret where it was let go.
        const swallow = (click: MouseEvent) => click.stopPropagation();
        window.addEventListener("click", swallow, { capture: true, once: true });
        setTimeout(() => window.removeEventListener("click", swallow, { capture: true }));
        drop(up.clientX, up.clientY, ...by(up));
      };
      const drop = (x: number, y: number, dx: number, dy: number) =>
        editor.update(() => {
          const node = $getNodeByKey(nodeKey);
          if (!node) return;
          let changed = false;
          if (!wrap) {
            const range = caretAt(x, y);
            changed = range !== null && $moveInLine(node, range);
          } else {
            const top = from.top + dy;
            const block = blockAt(root, "x" in wrap ? top : y);
            const target = block && $getNearestNodeFromDOMNode(block);
            if (!block || !$isElementNode(target)) return;
            const first = target.getFirstChild();
            if (!first) target.append(node);
            else if (!first.is(node)) first.insertBefore(node);
            const column = root.getBoundingClientRect();
            const below =
              (top - block.getBoundingClientRect().top) / zoom -
              parseFloat(getComputedStyle(block).paddingTop);
            $setFormat(node, {
              wrap:
                "x" in wrap
                  ? {
                      mode: wrap.mode,
                      x: clamp(Math.round(fromColumn(root, from.left + dx)), 0, 10_000),
                      y: clamp(Math.round(below), -10_000, 10_000),
                    }
                  : { mode: x < column.left + column.width / 2 ? "left" : "right" },
            });
            changed = true;
          }
          if (changed) {
            const selection = $createNodeSelection();
            selection.add(nodeKey);
            $setSelection(selection);
          }
        });
      // A peer's change to it while it is dragged ends the drag.
      const unwatch = editor.registerUpdateListener(({ editorState }) => {
        if (editorState.read(() => $getNodeByKey(nodeKey)) !== start) end();
      });
      const end = () => {
        document.removeEventListener("pointermove", onMove);
        document.removeEventListener("pointerup", onUp);
        document.removeEventListener("pointercancel", end);
        unwatch();
        own.style.pointerEvents = "";
        own.style.opacity = "";
        own.style.translate = "";
        setCaret(null);
        stop = null;
      };
      document.addEventListener("pointermove", onMove);
      document.addEventListener("pointerup", onUp);
      // A gesture the browser takes over (a scroll, say) moves nothing.
      document.addEventListener("pointercancel", end);
      stop = end;
    };

    element.style.touchAction = "none";
    element.addEventListener("pointerdown", onDown);
    return () => {
      stop?.();
      element.style.touchAction = "";
      element.removeEventListener("pointerdown", onDown);
    };
  }, [editor, elementRef, nodeKey]);

  useEffect(
    () =>
      editor.registerCommand(
        KEY_DOWN_COMMAND,
        (event) => {
          const nudge = NUDGES[event.key];
          const selection = $getSelection();
          const node = $getNodeByKey(nodeKey);
          const wrap = node && $getFormat(node).wrap;
          if (
            !nudge ||
            !(IS_APPLE ? event.metaKey : event.ctrlKey) ||
            event.altKey ||
            !$isNodeSelection(selection) ||
            !selection.has(nodeKey) ||
            !node ||
            !wrap ||
            !("x" in wrap)
          ) {
            return false;
          }
          event.preventDefault();
          const step = event.shiftKey ? 10 : 1;
          $setFormat(node, {
            wrap: {
              ...wrap,
              x: clamp(wrap.x + nudge[0] * step, 0, 10_000),
              y: clamp(wrap.y + nudge[1] * step, -10_000, 10_000),
            },
          });
          return true;
        },
        COMMAND_PRIORITY_LOW
      ),
    [editor, nodeKey]
  );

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
      // A turned one's sides are not along the grid's lines.
      const snaps = wrap && !rotation && editorRootElement;
      positioning.box = element.getBoundingClientRect();
      positioning.grids = snaps ? gridsUnder(editorRootElement) : [];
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
      const grids = event.altKey ? [] : positioning.grids;
      const snapped = (size: number, side: "width" | "height") => {
        if (!box || !grids.length) return size;
        if (side === "height")
          return (snapToGrid(grids, box.left, box.top + size * zoom).y - box.top) / zoom;
        return fromRight
          ? (box.right - snapToGrid(grids, box.right - size * zoom, box.top).x) / zoom
          : (snapToGrid(grids, box.left + size * zoom, box.top).x - box.left) / zoom;
      };
      if (isVertical && !isHorizontal) {
        const diff = positioning.direction & Direction.south ? down : -down;
        // Locked, the width the height gives stays inside the editor too.
        const most = lockAspect
          ? Math.min(maxHeightContainer, maxWidthContainer / positioning.ratio)
          : maxHeightContainer;
        height = clamp(snapped(positioning.startHeight + diff, "height"), minSize, most);
        if (lockAspect) width = height * positioning.ratio;
      } else {
        const diff = positioning.direction & Direction.east ? across : -across;
        width = clamp(snapped(positioning.startWidth + diff, "width"), minSize, maxWidthContainer);
        // A corner keeps its proportions.
        if (isVertical || lockAspect) height = width / positioning.ratio;
      }
      element.style.width = `${width}px`;
      element.style.height = `${height}px`;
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
    <div ref={controlWrapperRef}>
      {caret
        ? createPortal(
            <div
              aria-hidden
              className="pointer-events-none fixed z-50 w-0.5 bg-primary"
              style={caret}
            />,
            document.body
          )
        : null}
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
    </div>
  );
}
