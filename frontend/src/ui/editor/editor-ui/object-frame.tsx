/**
 * What is drawn over the page around the selected pictures and shapes: over
 * all of the page, so nothing on it covers their handles, and moving with
 * them as the text around them changes.
 */

import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { calculateZoomLevel } from "@lexical/utils";
import {
  $createNodeSelection,
  $createRangeSelection,
  $getNearestNodeFromDOMNode,
  $getNodeByKey,
  $isElementNode,
  $isRootOrShadowRoot,
  $isTextNode,
  $setSelection,
  type LexicalEditor,
  type LexicalNode,
  type NodeKey,
} from "lexical";
import {
  type CSSProperties,
  type MouseEvent,
  type PointerEvent,
  type ReactNode,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";

import { useEditorValue } from "@/ui/editor/editor-hooks/use-editor-value";
import { ArrangeButtons, PopUpBar } from "@/ui/editor/editor-ui/arrange-buttons";
import {
  $changeFormat,
  $objectFormat,
  $placeOf,
  $press,
  $putAcross,
  $putAt,
  $selectedObjects,
  $snapsFor,
  blockAt,
  boundsOf,
  boxOf,
} from "@/ui/editor/layers";
import { $getFormat, $setFormat } from "@/ui/editor/nodes/format-state";
import { showMarks, snapBox, snapCorner } from "@/ui/editor/page-grid";
import { cn } from "@/ui/lib/utils";

/** How far a press goes before it is a move, in px. */
const MOVE_FROM = 4;

/** `children` in a box over the page where those with `keys` are, as wide and
 *  as high as they are together, not turned. Only what says so in it takes the
 *  pointer, and none of it takes focus from the text. */
export function OverPage({
  editor,
  keys,
  children,
}: {
  editor: LexicalEditor;
  keys: readonly NodeKey[];
  children: ReactNode;
}) {
  const frame = useRef<HTMLDivElement>(null);
  // Null while none of them is on the page, as with a hidden one.
  const [box, setBox] = useState<Record<
    "left" | "top" | "width" | "height" | "room",
    number
  > | null>({
    left: 0,
    top: 0,
    width: 0,
    height: 0,
    room: 0,
  });
  const root = editor.getRootElement();
  const under = keys.join();

  useLayoutEffect(() => {
    if (!root) return;
    const measure = () => {
      const page = frame.current?.offsetParent;
      const boxes = under.split(",").flatMap((key) => boxOf(editor, key) ?? []);
      if (!page) return;
      if (!boxes.length) return setBox(null);
      const zoom = calculateZoomLevel(root, true);
      const from = page.getBoundingClientRect();
      const left = Math.min(...boxes.map((each) => each.left));
      const top = Math.min(...boxes.map((each) => each.top));
      const x = (left - from.left) / zoom - page.clientLeft + page.scrollLeft;
      const next = {
        left: x,
        room: page.clientWidth - x,
        top: (top - from.top) / zoom - page.clientTop + page.scrollTop,
        width: (Math.max(...boxes.map((each) => each.right)) - left) / zoom,
        height: (Math.max(...boxes.map((each) => each.bottom)) - top) / zoom,
      };
      setBox((was) =>
        !was ||
        (Object.keys(next) as (keyof typeof next)[]).some(
          (side) => Math.abs(was[side] - next[side]) > 0.1
        )
          ? next
          : was
      );
    };
    measure();
    const unwatch = editor.registerUpdateListener(measure);
    if (typeof ResizeObserver === "undefined") return unwatch;
    const observer = new ResizeObserver(measure);
    observer.observe(root);
    for (const key of under.split(",")) {
      const element = editor.getElementByKey(key);
      if (element) observer.observe(element);
    }
    return () => {
      unwatch();
      observer.disconnect();
    };
  }, [editor, root, under]);

  if (!root?.parentElement) return null;
  return createPortal(
    <div
      ref={frame}
      data-over-page
      className="pointer-events-none absolute z-5 select-none"
      style={
        box
          ? ({
              left: box.left,
              top: box.top,
              width: box.width,
              height: box.height,
              "--room": `${box.room}px`,
            } as CSSProperties)
          : { visibility: "hidden" }
      }
      onMouseDown={(event) => {
        // Not in what it opens, which is drawn elsewhere.
        if (event.currentTarget.contains(event.target as Node)) event.preventDefault();
      }}
    >
      {children}
    </div>,
    root.parentElement
  );
}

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

/** The click that ends a drag would select what it is let go on. */
const swallowClick = () => {
  const swallow = (click: Event) => click.stopPropagation();
  window.addEventListener("click", swallow, { capture: true, once: true });
  setTimeout(() => window.removeEventListener("click", swallow, { capture: true }));
};

/**
 * What takes the pointer over the selected pictures and shapes. Pressed, it
 * selects as a press on the page does. Dragged, it moves them, drawn on this
 * screen only until it is let go, then moved in one step to undo, keeping all
 * they hold: one in line goes where the caret is under the pointer; one at an
 * edge or on a line of its own, to the start of the paragraph or heading
 * there, on that side of the column or as far across it as it was dropped;
 * and what is behind or in front of the text, where it was dropped. What has
 * a place across the column snaps to the page, what else is on it and its
 * grid (`snapBox`) unless Alt is held. A peer changing any of them meanwhile ends the drag.
 */
export function MoveSurface({
  editor,
  className,
  onDoubleClick,
}: {
  editor: LexicalEditor;
  className?: string;
  onDoubleClick?: (event: MouseEvent) => void;
}) {
  const surface = useRef<HTMLDivElement>(null);
  const stop = useRef<(() => void) | null>(null);
  // Where a move in line or at an edge would put it, on the page.
  const [caret, setCaret] = useState<{ left: number; top: number; height: number } | null>(null);
  useEffect(() => () => stop.current?.(), []);

  const onDown = (down: PointerEvent) => {
    const root = editor.getRootElement();
    if (down.button !== 0 || !editor.isEditable() || !root) return;
    const { moving, edge, across, starts } = editor.read(() => {
      const free = $selectedObjects(true);
      const [first] = free;
      const layers = free.filter($placeOf);
      const picked = layers.length ? layers : free.length === 1 ? free : [];
      return {
        moving: picked.map((node) => node.getKey()),
        /** In the text, and whether at the start of a paragraph there. */
        edge:
          layers.length || !first
            ? null
            : ["left", "right", "topAndBottom"].includes($getFormat(first).wrap?.mode ?? ""),
        /** On a line of its own, it goes across the column with the pointer. */
        across: !layers.length && first && $getFormat(first).wrap?.mode === "topAndBottom",
        starts: picked,
      };
    });
    if (!moving.length) return;
    const elements = [...moving.map((key) => editor.getElementByKey(key)), surface.current];
    // What is turned snaps by the edges it is drawn with.
    const [from, own] = editor.read(() => [
      boundsOf(editor, starts, true),
      boundsOf(editor, starts),
    ]);
    if (!from || !own) return;
    // The pointer moves in px of the screen, and they in px of the page.
    const zoom = calculateZoomLevel(root, true);
    const snaps = edge === null || across ? editor.read(() => $snapsFor(editor, moving)) : null;
    if (snaps) {
      // It is its own box, not turned, that stays inside the column.
      const { left, right } = snaps.column;
      snaps.column = {
        left: left + from.left - own.left,
        right: right + from.right - own.right,
      };
    }
    let moved = false;
    /** How far they go with the pointer, or to what they snap to. */
    const by = (move: globalThis.PointerEvent): [number, number] => {
      const { left, top, marks } = snapBox(move.altKey ? null : snaps, {
        left: from.left + move.clientX - down.clientX,
        top: from.top + move.clientY - down.clientY,
        width: from.width,
        height: from.height,
      });
      showMarks(across ? marks.filter(({ width }) => width === 0) : marks);
      return [left - from.left, across ? move.clientY - down.clientY : top - from.top];
    };
    const sideAt = (x: number) => {
      const column = root.getBoundingClientRect();
      return x < column.left + column.width / 2 ? "left" : "right";
    };
    const caretFor = (move: { clientX: number; clientY: number }) => {
      if (edge === null) return null;
      if (edge) {
        const box = blockAt(root, move.clientY)?.getBoundingClientRect();
        return (
          box && {
            left: box[across ? "left" : sideAt(move.clientX)],
            top: box.top,
            height: Math.min(box.height, 24),
          }
        );
      }
      const box = caretAt(move.clientX, move.clientY)?.getClientRects()[0];
      return box && { left: box.left, top: box.top, height: box.height };
    };
    const onMove = (move: globalThis.PointerEvent) => {
      const pressed = Math.hypot(move.clientX - down.clientX, move.clientY - down.clientY);
      if (!moved && pressed < MOVE_FROM) return;
      moved = true;
      const [dx, dy] = by(move);
      for (const element of elements) {
        if (!element) continue;
        // Out of the pointer's way, so what is under it can be found, and
        // see-through, so the caret under it shows.
        element.style.pointerEvents = "none";
        element.style.opacity = "0.6";
        element.style.translate = `${dx / zoom}px ${dy / zoom}px`;
      }
      setCaret(caretFor(move) ?? null);
    };
    const onUp = (up: globalThis.PointerEvent) => {
      const to = by(up);
      end();
      if (!moved) return;
      swallowClick();
      drop(up.clientX, up.clientY, ...to);
    };
    const drop = (x: number, y: number, dx: number, dy: number) =>
      editor.update(() => {
        const nodes = $selectedObjects(true).filter((node) => moving.includes(node.getKey()));
        const [node] = nodes;
        if (!node) return;
        if (edge === null) {
          $putAt(
            editor,
            nodes.flatMap((each) => {
              const box = boxOf(editor, each.getKey());
              return box ? { node: each, left: box.left + dx, top: box.top + dy } : [];
            })
          );
          return;
        }
        if (edge) {
          const block = blockAt(root, y);
          const target = block && $getNearestNodeFromDOMNode(block);
          if (!$isElementNode(target)) return;
          const box = across ? boxOf(editor, node.getKey()) : null;
          const first = target.getFirstChild();
          // Dragged only across, it stays between the lines it is between.
          const stays = box && y >= box.top && y <= box.bottom;
          if (!first) target.append(node);
          else if (!stays && !first.is(node)) first.insertBefore(node);
          const { wrap } = $getFormat(node);
          if (box) $putAcross(editor, node, box.left + dx);
          else if (wrap && !("x" in wrap)) $setFormat(node, { wrap: { ...wrap, mode: sideAt(x) } });
        } else {
          const range = caretAt(x, y);
          if (!range || !$moveInLine(node, range)) return;
        }
        const selection = $createNodeSelection();
        selection.add(node.getKey());
        $setSelection(selection);
      });
    // A peer's change to one while it is dragged ends the drag.
    const unwatch = editor.registerUpdateListener(({ editorState }) => {
      if (editorState.read(() => starts.some((node) => $getNodeByKey(node.getKey()) !== node))) {
        end();
      }
    });
    const end = () => {
      document.removeEventListener("pointermove", onMove);
      document.removeEventListener("pointerup", onUp);
      document.removeEventListener("pointercancel", end);
      unwatch();
      for (const element of elements) {
        if (!element) continue;
        element.style.pointerEvents = "";
        element.style.opacity = "";
        element.style.translate = "";
      }
      setCaret(null);
      showMarks([]);
      stop.current = null;
    };
    document.addEventListener("pointermove", onMove);
    document.addEventListener("pointerup", onUp);
    // A gesture the browser takes over (a scroll, say) moves nothing.
    document.addEventListener("pointercancel", end);
    stop.current = end;
  };

  return (
    <>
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
      {/* The keyboard has the text's own commands and the panel. */}
      <div
        ref={surface}
        aria-hidden
        className={cn(
          "pointer-events-auto absolute inset-0 cursor-grab touch-none active:cursor-grabbing",
          className
        )}
        onPointerDown={onDown}
        onClick={({ nativeEvent }) =>
          editor.update(() => {
            $press(editor, nativeEvent, { over: true });
          })
        }
        onDoubleClick={onDoubleClick}
        onContextMenu={(event) => {
          // The page's own menu opens on what this is over.
          event.preventDefault();
          const under = document
            .elementsFromPoint(event.clientX, event.clientY)
            .find((element) => editor.getRootElement()?.contains(element));
          under?.dispatchEvent(new window.MouseEvent("contextmenu", event.nativeEvent));
        }}
      />
    </>
  );
}

/** The corners of a frame around several: which way each is from the middle,
 *  and where it is drawn. */
const CORNERS = [
  { across: -1, down: -1, className: "-top-2.5 -left-2.5 cursor-nwse-resize" },
  { across: 1, down: -1, className: "-top-2.5 -right-2.5 cursor-nesw-resize" },
  { across: 1, down: 1, className: "-right-2.5 -bottom-2.5 cursor-nwse-resize" },
  { across: -1, down: 1, className: "-bottom-2.5 -left-2.5 cursor-nesw-resize" },
] as const;

/** The smallest side a part is made, in px. */
const LEAST = 16;

/** The frame around what is selected where that is several, or one that is
 *  locked: moved as one, and resized by its corners in proportion. */
export function ObjectsFrame({ editing }: { editing: boolean }) {
  const [editor] = useLexicalComposerContext();
  const frame = useRef<HTMLDivElement>(null);
  const [scaling, setScaling] = useState(false);
  const { keys, layers, locked } = useEditorValue(editor, () => {
    const selected = $selectedObjects();
    const isLocked = selected.some((node) => $getFormat(node).locked);
    return {
      keys: selected.length > 1 || isLocked ? selected.map((node) => node.getKey()) : [],
      layers: selected.every((node) => $placeOf(node) !== null),
      locked: isLocked,
    };
  });
  if (!keys.length) return null;

  const onCorner = (down: PointerEvent<HTMLDivElement>, across: 1 | -1, vertical: 1 | -1) => {
    const root = editor.getRootElement();
    if (!root) return;
    down.preventDefault();
    const zoom = calculateZoomLevel(root, true);
    const boxes = keys.flatMap((key) => {
      const box = boxOf(editor, key);
      return box ? { key, box } : [];
    });
    const bounds = editor.read(() => boundsOf(editor, $selectedObjects()));
    if (!bounds) return;
    // The corner across from it stays where it is.
    const fixed = {
      x: across > 0 ? bounds.left : bounds.right,
      y: vertical > 0 ? bounds.top : bounds.bottom,
    };
    const least = Math.max(
      ...boxes.map(({ box }) => (LEAST * zoom) / Math.min(box.width, box.height))
    );
    const most = root.getBoundingClientRect().width / bounds.width;
    const snaps = editor.read(() => $snapsFor(editor, keys));
    let scale = 1;
    const at = (box: DOMRect) => ({
      left: fixed.x + (box.left - fixed.x) * scale,
      top: fixed.y + (box.top - fixed.y) * scale,
    });
    const show = (element: HTMLElement | null, box: DOMRect) => {
      if (!element) return;
      const { left, top } = at(box);
      element.style.transformOrigin = "0 0";
      element.style.transform = `translate(${(left - box.left) / zoom}px, ${(top - box.top) / zoom}px) scale(${scale})`;
    };
    const onMove = (move: globalThis.PointerEvent) => {
      setScaling(true);
      const dx = move.clientX - down.clientX;
      const dy = move.clientY - down.clientY;
      // In proportion, by the side the pointer has moved more of.
      const byWidth = Math.abs(dx) / bounds.width >= Math.abs(dy) / bounds.height;
      const asked = byWidth
        ? 1 + (dx * across) / bounds.width
        : 1 + (dy * vertical) / bounds.height;
      const { left, top, wide } = snapCorner(
        move.altKey ? null : snaps,
        {
          left: fixed.x + across * bounds.width * asked,
          top: fixed.y + vertical * bounds.height * asked,
        },
        byWidth
      );
      const to = wide
        ? ((left - fixed.x) * across) / bounds.width
        : ((top - fixed.y) * vertical) / bounds.height;
      scale = Math.min(Math.max(to, least), most);
      for (const { key, box } of boxes) show(editor.getElementByKey(key), box);
      show(frame.current, bounds);
    };
    const end = () => {
      setScaling(false);
      showMarks([]);
      document.removeEventListener("pointermove", onMove);
      document.removeEventListener("pointerup", onUp);
      document.removeEventListener("pointercancel", end);
      for (const element of [...keys.map((key) => editor.getElementByKey(key)), frame.current]) {
        if (!element) continue;
        element.style.transform = "";
        element.style.transformOrigin = "";
      }
    };
    const onUp = () => {
      end();
      if (scale === 1) return;
      swallowClick();
      editor.update(() => {
        const places = $selectedObjects(true).flatMap((node) => {
          const found = boxes.find(({ key }) => key === node.getKey());
          return found ? { node, ...at(found.box) } : [];
        });
        // What is hidden among them too, where its size is known.
        for (const node of $selectedObjects(true)) {
          const { width, height } = $objectFormat(editor, node);
          if (!width || !height) continue;
          $changeFormat(editor, node, { width: width * scale, height: height * scale });
        }
        $putAt(editor, places, scale);
      });
    };
    document.addEventListener("pointermove", onMove);
    document.addEventListener("pointerup", onUp);
    document.addEventListener("pointercancel", end);
  };

  const movable = editing && layers && !locked;
  return (
    <>
      {keys.map((key) => (
        <OverPage key={key} editor={editor} keys={[key]}>
          <div
            className={cn(
              "absolute inset-0 ring-1",
              locked ? "ring-muted-foreground" : "ring-primary/60"
            )}
          />
        </OverPage>
      ))}
      {movable ? (
        <OverPage editor={editor} keys={keys}>
          <div ref={frame} className="absolute inset-0">
            <MoveSurface
              editor={editor}
              className="ring-2 ring-primary"
              onDoubleClick={({ nativeEvent }) =>
                editor.update(() => {
                  $press(editor, nativeEvent, { over: true, part: true });
                })
              }
            />
            {CORNERS.map(({ across, down, className }) => (
              <div
                key={className}
                aria-hidden
                className={cn(
                  "pointer-events-auto absolute size-2 touch-none bg-primary",
                  className
                )}
                onPointerDown={(event) => onCorner(event, across, down)}
              />
            ))}
          </div>
          {scaling ? null : (
            <PopUpBar>
              <ArrangeButtons grouping />
            </PopUpBar>
          )}
        </OverPage>
      ) : null}
    </>
  );
}
