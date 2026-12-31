/**
 * The document's pictures and shapes as layers: which is over which, which
 * are grouped, which are selected, and moving several as one.
 *
 * Behind and in front of the text are two stacks, the text between them; a
 * picture or a shape in line or at an edge is in the text. A group's parts are
 * next to each other in their stack and share a paragraph, so the group stays
 * together as the text around it changes.
 */

import { calculateZoomLevel } from "@lexical/utils";
import {
  $createNodeSelection,
  $getNearestNodeFromDOMNode,
  $getRoot,
  $getSelection,
  $isElementNode,
  $isNodeSelection,
  $setSelection,
  type ElementNode,
  type LexicalEditor,
  type LexicalNode,
  type NodeKey,
} from "lexical";

import { $isHeaderFooterNode } from "@/ui/editor/extensions/header-footer-extension";
import {
  $canWrap,
  $getFormat,
  $setFormat,
  $setWrap,
  acrossAt,
  type Format,
  fromColumn,
  ORDER_LIMIT,
  type Wrap,
} from "@/ui/editor/nodes/format-state";
import { $isImageNode, type ImageNode } from "@/ui/editor/nodes/image-node";
import { $isShapeNode, type ShapeNode } from "@/ui/editor/nodes/shape-node";
import { marginsOf, type Snaps, sheetsOf, snapsUnder, turnedBox } from "@/ui/editor/page-grid";

/** What can be a layer: a picture or a shape. */
export type ObjectNode = ImageNode | ShapeNode;

export const $isObjectNode = (node: LexicalNode | null | undefined): node is ObjectNode =>
  $isImageNode(node) || $isShapeNode(node);

export type Side = "front" | "behind";

/** How far apart two neighbours' places are to begin with, as in Word. */
const GAP = 1024;

/** The blocks text wraps in, as the page's CSS names them. */
const TEXT_BLOCKS = ["P", "H1", "H2", "H3", "H4", "H5", "H6"];

const isTextBlock = (element: Element) =>
  TEXT_BLOCKS.includes(element.tagName) &&
  element.parentElement?.classList.contains("ContentEditable__root") === true;

/** The paragraph or heading at the top level at height `y`, else the nearest
 *  above it, else the first: where a picture or a shape out of the text's
 *  line is moved to. */
export const blockAt = (root: HTMLElement, y: number): HTMLElement | null => {
  let found: HTMLElement | null = null;
  for (const child of root.children) {
    if (!(child instanceof HTMLElement) || !isTextBlock(child)) continue;
    if (found && child.getBoundingClientRect().top > y) break;
    found = child;
  }
  return found;
};

// What there is

const $collect = (element: ElementNode, found: ObjectNode[]): ObjectNode[] => {
  for (let child = element.getFirstChild(); child; child = child.getNextSibling()) {
    if ($isObjectNode(child)) found.push(child);
    else if ($isElementNode(child) && !$isHeaderFooterNode(child)) $collect(child, found);
  }
  return found;
};

/** Where `node` is behind or in front of the text; null in the text or where text cannot wrap. */
export const $placeOf = (node: LexicalNode): Extract<Wrap, { y: number }> | null => {
  const { wrap } = $getFormat(node);
  return wrap && "y" in wrap && $canWrap(node) ? wrap : null;
};

const $orderOf = (node: LexicalNode) => $getFormat(node).order;
const $groupIdOf = (node: LexicalNode) => $getFormat(node).group?.id;

/** The layers: those in front of the text and those behind it, the one on top
 *  first, and those in the text, in the order it is read. */
export function $layers(): Record<Side | "text", ObjectNode[]> {
  const all = $collect($getRoot(), []);
  const stack = (side: Side) =>
    all
      .filter((node) => $placeOf(node)?.mode === side)
      .reverse()
      .sort((a, b) => $orderOf(b) - $orderOf(a));
  return {
    front: stack("front"),
    text: all.filter((node) => !$placeOf(node)),
    behind: stack("behind"),
  };
}

/** A stack's nodes with each group's parts together, where its first is. */
export function $units(nodes: readonly ObjectNode[]): ObjectNode[][] {
  const units = new Map<string, ObjectNode[]>();
  for (const node of nodes) {
    const id = $groupIdOf(node) ?? `node ${node.getKey()}`;
    units.set(id, [...(units.get(id) ?? []), node]);
  }
  return [...units.values()];
}

/** `nodes` once each, the one on top first; of those in the text, the later. */
function $topFirst(nodes: readonly ObjectNode[]): ObjectNode[] {
  const { front, text, behind } = $layers();
  const keys = new Set(nodes.map((node) => node.getKey()));
  return [...front, ...text.reverse(), ...behind].filter((node) => keys.has(node.getKey()));
}

/** `node`, or every part of the group it is in. */
const $unitOf = (node: ObjectNode): ObjectNode[] => {
  const place = $placeOf(node);
  const id = $groupIdOf(node);
  return place && id ? $layers()[place.mode].filter((each) => $groupIdOf(each) === id) : [node];
};

/** The selected pictures and shapes, in the order the document has them;
 *  `free`, those that are not locked. */
export function $selectedObjects(free = false): ObjectNode[] {
  const selection = $getSelection();
  if (!$isNodeSelection(selection)) return [];
  return selection
    .getNodes()
    .filter($isObjectNode)
    .filter((node) => !free || !$getFormat(node).locked)
    .sort((a, b) => (a.is(b) ? 0 : a.isBefore(b) ? -1 : 1));
}

/** Whether `nodes` are all of one group, and nothing else. */
export const $isOneGroup = (nodes: readonly ObjectNode[]): boolean =>
  nodes.length > 1 &&
  $groupIdOf(nodes[0]) !== undefined &&
  $unitOf(nodes[0]).length === nodes.length &&
  nodes.every((node) => $groupIdOf(node) === $groupIdOf(nodes[0]));

export function $selectObjects(keys: readonly NodeKey[]): void {
  const selection = $createNodeSelection();
  for (const key of keys) selection.add(key);
  $setSelection(keys.length ? selection : null);
}

// Pressing

/** The picture or the shape an element on the page is part of. */
const $objectOf = (element: Element): ObjectNode | null => {
  if (element.closest("button")) return null;
  const node = $getNearestNodeFromDOMNode(element);
  return $isObjectNode(node) ? node : null;
};

/** Select what a press is on: a group whole, or one part of it with `part` or
 *  once one of its parts is selected. With Shift or Ctrl, it is added to what
 *  is selected or taken out of it. Pressed on the text, what is behind it
 *  there is selected only where there are no words; `over`, the press was on
 *  what is drawn over the page, and the top picture or shape there is the one.
 *  False where the press is on none. */
export function $press(
  editor: LexicalEditor,
  event: MouseEvent,
  { part = false, over = false } = {}
): boolean {
  const root = editor.getRootElement();
  const target = event.target;
  if (!root || !(target instanceof Element)) return false;
  // In a caption or a shape's words, the press is theirs.
  const inWords = (element: Element) => {
    const words = element.closest('[contenteditable="true"]');
    return words !== null && words !== root && root.contains(words) ? words : null;
  };
  let node: ObjectNode | null = null;
  if (!over) {
    if (inWords(target)) return false;
    node = $objectOf(target);
  }
  if (!node && (over || isTextBlock(target))) {
    for (const element of document.elementsFromPoint(event.clientX, event.clientY)) {
      if (!root.contains(element)) continue;
      const words = over && !part && inWords(element);
      if (words instanceof HTMLElement) {
        $setSelection(null);
        words.focus();
        return true;
      }
      node = $objectOf(element);
      if (node) break;
    }
  }
  if (!node) return false;

  const selected = $selectedObjects();
  const has = (each: ObjectNode) => selected.some((other) => other.is(each));
  const unit = $unitOf(node);
  if (event.shiftKey || event.ctrlKey || event.metaKey) {
    const others = selected.filter((each) => !unit.some((other) => other.is(each)));
    const next = unit.every(has) ? others : [...others, ...unit];
    $selectObjects(next.map((each) => each.getKey()));
    return true;
  }
  const inside = selected.length === 1 && unit.length > 1 && unit.some(has);
  $selectObjects((part || inside ? [node] : unit).map((each) => each.getKey()));
  return true;
}

// Order

/** Give a stack this order, front first, changing only `moved`; the whole of
 *  it where two that stay have no places left between them. */
function $stackAs(stack: readonly ObjectNode[], moved: ReadonlySet<NodeKey>): void {
  const isMoved = (node: ObjectNode | undefined) => node && moved.has(node.getKey());
  const orders = new Map<ObjectNode, number>();
  for (let start = 0; start < stack.length; start++) {
    if (!isMoved(stack[start])) continue;
    let end = start;
    while (isMoved(stack[end])) end++;
    const count = end - start;
    const over = stack[start - 1];
    const under = stack[end];
    const low = under ? $orderOf(under) : over ? $orderOf(over) - GAP * (count + 1) : 0;
    const high = over ? $orderOf(over) : low + GAP * (count + 1);
    const step = Math.floor((high - low) / (count + 1));
    if (step < 1 || Math.max(Math.abs(high), Math.abs(low)) > ORDER_LIMIT) {
      for (const [index, node] of stack.entries()) {
        orders.set(node, (stack.length - index) * GAP);
      }
      break;
    }
    for (let index = start; index < end; index++) {
      orders.set(stack[index], high - step * (index - start + 1));
    }
    start = end;
  }
  for (const [node, order] of orders) {
    if ($orderOf(node) !== order) $setFormat(node, { order });
  }
}

export type Arrange = "forward" | "front" | "backward" | "back";

const overlap = (editor: LexicalEditor, one: ObjectNode[], other: ObjectNode[]) => {
  const [a, b] = [boundsOf(editor, one), boundsOf(editor, other)];
  return a && b
    ? a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom
    : false;
};

/** Move what is selected in its stack: past the next one it overlaps, or the
 *  next one where it overlaps none; or all the way. A part of a group selected
 *  without the others moves inside its group. */
export function $arrange(editor: LexicalEditor, how: Arrange): void {
  const selected = $selectedObjects(true);
  const layers = $layers();
  const isSelected = (node: ObjectNode) => selected.some((each) => each.is(node));
  const up = how === "forward" || how === "front";
  const moveIn = (units: ObjectNode[][]): ObjectNode[][] => {
    // From the end it moves to, so one moved does not pass another.
    const order = up ? [...units] : [...units].reverse();
    let settled = 0;
    for (const unit of [...order].filter((each) => each.every(isSelected))) {
      const from = order.indexOf(unit);
      let to = settled;
      if (how === "forward" || how === "backward") {
        const ahead = order.slice(settled, from);
        const next = ahead.map((each) => overlap(editor, each, unit)).lastIndexOf(true);
        to = settled + (next < 0 ? Math.max(0, ahead.length - 1) : next);
      }
      order.splice(from, 1);
      order.splice(to, 0, unit);
      if (to === settled) settled++;
    }
    return up ? order : order.reverse();
  };
  for (const side of ["front", "behind"] as const) {
    const units = $units(layers[side]).map((unit) =>
      unit.some(isSelected) && !unit.every(isSelected)
        ? moveIn(unit.map((node) => [node])).flat()
        : unit
    );
    const next = moveIn(units).flat();
    if (next.some((node, index) => !node.is(layers[side][index]))) {
      $stackAs(next, new Set(selected.map((node) => node.getKey())));
    }
  }
}

/** Which ways what is selected can still move. */
export function $canArrange(): { up: boolean; down: boolean } {
  const selected = $selectedObjects(true);
  const layers = $layers();
  const moves = { up: false, down: false };
  for (const side of ["front", "behind"] as const) {
    const own = selected.length === 1 ? $unitOf(selected[0]) : [];
    // A part of a group on its own moves inside it.
    const stack =
      own.length > 1 ? own.filter((node) => $placeOf(node)?.mode === side) : layers[side];
    const flags = stack.map((node) => selected.some((each) => each.is(node)));
    if (!flags.includes(true)) continue;
    moves.up ||= flags.lastIndexOf(true) > flags.filter(Boolean).length - 1;
    moves.down ||= flags.indexOf(true) < flags.length - flags.filter(Boolean).length;
  }
  return moves;
}

/** Lay `nodes` out as `mode`, over everything else there: a new layer goes on
 *  top of the ones it joins. */
export function $wrapAs(
  editor: LexicalEditor,
  nodes: readonly ObjectNode[],
  mode: Parameters<typeof $setWrap>[2]
): void {
  const moving = nodes.filter((node) => ($getFormat(node).wrap?.mode ?? "inline") !== mode);
  const layered = mode === "front" || mode === "behind";
  // A group is behind or in front of the text as one, and in the text its
  // parts are on their own.
  const all = $topFirst(moving.flatMap((node) => (layered ? $unitOf(node) : [node])));
  const stack = layered ? $layers()[mode] : [];
  for (const node of all) {
    // The rest of its line is measured from its width, so one shown at the
    // size it came with keeps that.
    if (mode === "topAndBottom" && $isImageNode(node) && typeof node.__width !== "number") {
      const { width } = $objectFormat(editor, node);
      if (width) $changeFormat(editor, node, { width });
    }
    $setWrap(editor, node, mode);
    if (!layered && $groupIdOf(node)) $setFormat(node, { group: null });
  }
  if (stack.length) $stackAs([...all, ...stack], new Set(all.map((node) => node.getKey())));
}

// Where they are on the screen

/** One's box on the screen, before it is turned; null where it is not
 *  drawn. */
export const boxOf = (editor: LexicalEditor, key: NodeKey): DOMRect | null => {
  const box = editor.getElementByKey(key)?.getBoundingClientRect();
  return box?.width ? box : null;
};

/** The box around several, or with `turned`, around them as they are drawn. */
export function boundsOf(
  editor: LexicalEditor,
  nodes: readonly ObjectNode[],
  turned = false
): DOMRect | null {
  const boxes = nodes.flatMap((node) => {
    const box = boxOf(editor, node.getKey());
    if (!box) return [];
    return turned ? turnedBox(box, $getFormat(node).rotation) : box;
  });
  if (!boxes.length) return null;
  const left = Math.min(...boxes.map((box) => box.left));
  const top = Math.min(...boxes.map((box) => box.top));
  return new DOMRect(
    left,
    top,
    Math.max(...boxes.map((box) => box.right)) - left,
    Math.max(...boxes.map((box) => box.bottom)) - top
  );
}

/** What those with `keys` snap to as they are dragged: the pages, and the
 *  other pictures and shapes on them. */
export function $snapsFor(editor: LexicalEditor, keys: readonly NodeKey[]): Snaps {
  const root = editor.getRootElement() as HTMLElement;
  const others = $collect($getRoot(), []).filter((node) => !keys.includes(node.getKey()));
  return snapsUnder(
    root,
    columnOf(root, calculateZoomLevel(root, true)),
    others.flatMap((node) => boundsOf(editor, [node], true) ?? [])
  );
}

/** The farthest a layer is put from its line, in px. */
const FAR = 10_000;

const clamp = (value: number, min: number, max: number) => Math.min(Math.max(value, min), max);

/** Put layers where they are to be on the screen, each kept by the paragraph
 *  or heading under its top edge, and a group's all by the one under the
 *  group's. What is hidden of a group goes along with the rest, `scale` times
 *  as far from it as it was. */
export function $putAt(
  editor: LexicalEditor,
  places: readonly { node: ObjectNode; left: number; top: number }[],
  scale = 1
): void {
  const root = editor.getRootElement();
  if (!root || !places.length) return;
  const zoom = calculateZoomLevel(root, true);
  const units = $units(places.map(({ node }) => node));
  const at = new Map(places.map((place) => [place.node.getKey(), place]));
  // Past the column's left edge, all of them stop as far from each other as
  // they were.
  const out = Math.min(0, ...places.map(({ left }) => fromColumn(root, left)));
  // Measured before any of them moves.
  const moves = units.flatMap((unit) => {
    const block = blockAt(root, Math.min(...unit.map((node) => at.get(node.getKey())?.top ?? 0)));
    const target = block && $getNearestNodeFromDOMNode(block);
    if (!block || !$isElementNode(target)) return [];
    const line =
      block.getBoundingClientRect().top + parseFloat(getComputedStyle(block).paddingTop) * zoom;
    const shown = unit.map((node) => {
      const { left = 0, top = 0 } = at.get(node.getKey()) ?? {};
      return { node, target, x: fromColumn(root, left) - out, y: (top - line) / zoom };
    });
    const [first] = shown;
    const from = $placeOf(first.node);
    const others = $unitOf(first.node).filter((node) => !at.has(node.getKey()));
    if (!from || others.some((node) => !$getFormat(node).hidden)) return shown;
    const hidden = others.flatMap((node) => {
      const place = $placeOf(node);
      if (!place || !node.getParent()?.is(first.node.getParent())) return [];
      const x = first.x + (place.x - from.x) * scale;
      return [{ node, target, x, y: first.y + (place.y - from.y) * scale }];
    });
    return [...shown, ...hidden];
  });
  for (const { node, target, x, y } of moves) {
    // Before the words, after the layers there already.
    let after: LexicalNode | null = null;
    let next = target.getFirstChild();
    while (next && !next.is(node) && $placeOf(next)) {
      after = next;
      next = next.getNextSibling();
    }
    if (!next?.is(node)) {
      if (after) after.insertAfter(node);
      else if (next) next.insertBefore(node);
      else target.append(node);
    }
    const mode = $getFormat(node).wrap?.mode === "behind" ? "behind" : "front";
    $setFormat(node, {
      wrap: { mode, x: clamp(Math.round(x), 0, FAR), y: clamp(Math.round(y), -FAR, FAR) },
    });
  }
}

/** Move layers by the arrow keys' step, from where they are, all of them as
 *  far as the first to reach the edge. */
export function $nudge(nodes: readonly ObjectNode[], dx: number, dy: number): void {
  const placed = nodes.flatMap((node) => {
    const place = $placeOf(node);
    return place ? [{ node, place }] : [];
  });
  const xs = placed.map(({ place }) => place.x);
  const ys = placed.map(({ place }) => place.y);
  const x = clamp(dx, -Math.min(...xs), FAR - Math.max(...xs));
  const y = clamp(dy, -FAR - Math.min(...ys), FAR - Math.max(...ys));
  for (const { node, place } of placed) {
    $setFormat(node, { wrap: { ...place, x: place.x + x, y: place.y + y } });
  }
}

export type Edge = "left" | "center" | "right" | "top" | "middle" | "bottom";

/** What of the selection can be lined up: what is behind or in front of the
 *  text, or one alone on a line of its own. `groups` has each group as one,
 *  and `parts` too, unless one group is all there is: then its parts. */
function $toAlign() {
  const free = $selectedObjects(true);
  const layers = free.filter($placeOf);
  const [first] = free;
  const alone =
    free.length === 1 && $canWrap(first) && $getFormat(first).wrap?.mode === "topAndBottom";
  const nodes = alone ? free : layers;
  const groups = $units(nodes);
  return { layers, groups, parts: $isOneGroup(nodes) ? nodes.map((node) => [node]) : groups };
}

/** Which ways what is selected can be lined up. */
export function $canAlign() {
  const { layers, parts } = $toAlign();
  return {
    /** With each other, and not with the page alone. */
    together: parts.length > 1,
    across: parts.length > 0,
    down: layers.length > 0,
    distribute: parts.length > 2,
  };
}

/** Move each of `units` as one, so its box, as it is drawn, starts where
 *  `to` says. */
function $moveUnits(
  editor: LexicalEditor,
  units: readonly ObjectNode[][],
  to: (box: DOMRect, unit: ObjectNode[]) => { left?: number; top?: number }
): void {
  const places = units.flatMap((unit) => {
    const box = boundsOf(editor, unit, true);
    if (!box) return [];
    const { left = box.left, top = box.top } = to(box, unit);
    return unit.flatMap((node) => {
      const own = boxOf(editor, node.getKey());
      return own ? { node, left: own.left + left - box.left, top: own.top + top - box.top } : [];
    });
  });
  if (places.some(({ node }) => $placeOf(node))) $putAt(editor, places);
  else for (const { node, left } of places) $putAcross(editor, node, left);
}

/** Line up what is selected along `edge`: with each other, each group as one
 *  and one group's parts with each other; or one alone, and all with `toPage`,
 *  with the page each is on. */
export function $lineUp(editor: LexicalEditor, edge: Edge, toPage = false): void {
  const root = editor.getRootElement();
  const { groups, parts } = $toAlign();
  const together = !toPage && parts.length > 1;
  const units = together ? parts : groups;
  const shared = together ? boundsOf(editor, units.flat(), true) : null;
  const down = edge === "top" || edge === "middle" || edge === "bottom";
  if (!root || (!together && down && !sheetsOf(root).length)) return;
  $moveUnits(editor, units, (box) => {
    const bounds = shared ?? pageBoxOf(root, box);
    const across = bounds.width - box.width;
    const below = bounds.height - box.height;
    return {
      left: { left: bounds.left },
      center: { left: bounds.left + across / 2 },
      right: { left: bounds.left + across },
      top: { top: bounds.top },
      middle: { top: bounds.top + below / 2 },
      bottom: { top: bounds.top + below },
    }[edge];
  });
}

/** Make the gaps between what is selected the same, across or down, the first
 *  and the last of them staying where they are. */
export function $distribute(editor: LexicalEditor, way: "across" | "down"): void {
  const [start, size] =
    way === "across" ? (["left", "width"] as const) : (["top", "height"] as const);
  const row = $toAlign()
    .parts.flatMap((unit) => {
      const box = boundsOf(editor, unit, true);
      return box ? { unit, box } : [];
    })
    .sort((a, b) => a.box[start] + a.box[size] / 2 - (b.box[start] + b.box[size] / 2));
  if (row.length < 3) return;
  const last = row[row.length - 1].box;
  const filled = row.reduce((sum, { box }) => sum + box[size], 0);
  // Less than none where they overlap, and then all by as much.
  const gap = (last[start] + last[size] - row[0].box[start] - filled) / (row.length - 1);
  let next = row[0].box[start];
  const starts = new Map<ObjectNode[], number>();
  for (const { unit, box } of row) {
    starts.set(unit, next);
    next += box[size] + gap;
  }
  $moveUnits(
    editor,
    row.map(({ unit }) => unit),
    (_, unit) => ({ [start]: starts.get(unit) })
  );
}

/** Put one on a line of its own where its left edge is to be on the screen. */
export function $putAcross(editor: LexicalEditor, node: ObjectNode, left: number): void {
  const root = editor.getRootElement();
  const { wrap } = $getFormat(node);
  if (root && wrap?.mode === "topAndBottom") {
    $setFormat(node, { wrap: { ...wrap, x: acrossAt(root, left) } });
  }
}

/** The column the text runs in, on the screen. */
const columnOf = (root: HTMLElement, zoom: number) => {
  const box = root.getBoundingClientRect();
  const { paddingLeft, paddingRight } = getComputedStyle(root);
  const left = parseFloat(paddingLeft) * zoom;
  return new DOMRect(
    box.left + left,
    box.top,
    box.width - left - parseFloat(paddingRight) * zoom,
    box.height
  );
};

/** What the page a box is on has between its margins, on the screen; all of
 *  the column off pages. */
const pageBoxOf = (root: HTMLElement, box: DOMRect): DOMRect => {
  const zoom = calculateZoomLevel(root, true);
  const column = columnOf(root, zoom);
  const sheets = sheetsOf(root);
  const boxes = sheets.map((sheet) => sheet.getBoundingClientRect());
  const index = Math.max(0, pageAt(boxes, box));
  if (!sheets[index]) return column;
  const [top, , bottom] = marginsOf(sheets[index], zoom);
  const { top: from, height } = boxes[index];
  return new DOMRect(column.left, from + top, column.width, height - top - bottom);
};

// Groups

/** The page, of `sheets` from the top, that a box is on: the last whose top is
 *  above its middle, or -1 with none. */
export const pageAt = (sheets: readonly DOMRect[], box: { top: number; height: number }) =>
  sheets.filter((sheet) => sheet.top <= box.top + Math.min(box.height, sheet.height) / 2).length -
  1;

/** Whether `nodes` can be made one group: two or more layers, none locked, on
 *  one page, that are not one already. */
export function $canGroup(editor: LexicalEditor, nodes: readonly ObjectNode[]): boolean {
  const pages = sheetsOf(editor.getRootElement()).map((sheet) => sheet.getBoundingClientRect());
  const pageOf = (node: ObjectNode) => {
    const box = boxOf(editor, node.getKey());
    return box ? pageAt(pages, box) : null;
  };
  return (
    nodes.length > 1 &&
    nodes.every((node) => $placeOf(node) && !$getFormat(node).locked && pageOf(node) !== null) &&
    new Set(nodes.map(pageOf)).size === 1 &&
    !$isOneGroup(nodes)
  );
}

/** Make `nodes` one group, where the one on top is in its stack, any groups
 *  among them becoming part of it. */
export function $group(editor: LexicalEditor, nodes: readonly ObjectNode[]): void {
  if (!$canGroup(editor, nodes)) return;
  const id = Array.from(crypto.getRandomValues(new Uint8Array(8)), (byte) =>
    byte.toString(16).padStart(2, "0")
  ).join("");
  const layers = $layers();
  const isIn = (node: ObjectNode) => nodes.some((each) => each.is(node));
  const parts = [...layers.front, ...layers.behind].filter(isIn);
  const mode = $placeOf(parts[0])?.mode ?? "front";
  const places = parts.flatMap((node) => {
    const box = boxOf(editor, node.getKey());
    return box ? { node, left: box.left, top: box.top } : [];
  });
  const top = layers[mode].findIndex(isIn);
  const stack = layers[mode].filter((node) => !isIn(node));
  stack.splice(top, 0, ...parts);
  for (const node of parts) {
    const place = $placeOf(node);
    $setFormat(node, { group: { id, name: "" }, ...(place && { wrap: { ...place, mode } }) });
  }
  $stackAs(stack, new Set(parts.map((node) => node.getKey())));
  $putAt(editor, places);
  $selectObjects(parts.map((node) => node.getKey()));
}

/** Take apart every group that has a part in `nodes`. */
export function $ungroup(nodes: readonly ObjectNode[]): void {
  for (const node of nodes.flatMap($unitOf)) {
    if ($groupIdOf(node)) $setFormat(node, { group: null });
  }
}

/** Where the list of layers lets go of some: in the text, or in a stack above
 *  `before` or at its bottom; in the group `group`, or in none. */
export interface LayerPlace {
  side: Side | "text";
  before: NodeKey | null;
  group: string | null;
}

/** Move `nodes` to `to` in the list of layers. */
export function $moveLayers(
  editor: LexicalEditor,
  nodes: readonly ObjectNode[],
  { side, before, group }: LayerPlace
): void {
  const moving = $topFirst(nodes).filter((node) => !$getFormat(node).locked && $canWrap(node));
  if (!moving.length) return;
  if (side === "text") {
    for (const node of moving) {
      if (!$placeOf(node)) continue;
      $setWrap(editor, node, "inline");
      if ($groupIdOf(node)) $setFormat(node, { group: null });
    }
    return;
  }
  const isMoving = (node: ObjectNode) => moving.some((each) => each.is(node));
  const all = $layers()[side];
  const stack = all.filter((node) => !isMoving(node));
  // The one below where they go, or the next that is not going with them.
  const under = all
    .slice(all.findIndex((node) => node.getKey() === before))
    .find((node) => !isMoving(node));
  const at = before && under ? stack.indexOf(under) : -1;
  const parts = stack.filter((node) => $groupIdOf(node) === group && group !== null);
  // Several that were one group stay one, wherever they go.
  const kept = $isOneGroup(moving) ? $getFormat(moving[0]).group : null;
  const joined = parts.length ? $getFormat(parts[0]).group : kept;
  const places = [...parts, ...moving].flatMap((node) => {
    const box = boxOf(editor, node.getKey());
    return box ? { node, left: box.left, top: box.top } : [];
  });
  for (const node of moving) {
    if ($placeOf(node)?.mode !== side) $setWrap(editor, node, side);
    if ($groupIdOf(node) !== joined?.id) $setFormat(node, { group: joined });
  }
  stack.splice(at < 0 ? stack.length : at, 0, ...moving);
  $stackAs(stack, new Set(moving.map((node) => node.getKey())));
  if (parts.length) $putAt(editor, places);
}

// Format

/** What the Format tab and the bars change: a picture's or a shape's format,
 *  its size, and a shape's preset and fill. */
export type ObjectFormat = Format & { width: number; height: number; fill: string; shape: string };

/** `node`'s format as it shows: the size it is drawn at, a picture's
 *  proportions locked unless they were unlocked. */
export function $objectFormat(editor: LexicalEditor, node: ObjectNode): ObjectFormat {
  const format = $getFormat(node);
  if ($isShapeNode(node)) {
    const { __width: width, __height: height, __fill: fill, __shape: shape } = node;
    return { ...format, lockAspect: format.lockAspect === true, width, height, fill, shape };
  }
  const drawn = editor.getElementByKey(node.getKey())?.querySelector("img");
  const width = typeof node.__width === "number" ? node.__width : (drawn?.offsetWidth ?? 0);
  const lockAspect = format.lockAspect !== false;
  const height =
    !lockAspect && typeof node.__height === "number"
      ? node.__height
      : drawn?.naturalWidth
        ? Math.round((width * drawn.naturalHeight) / drawn.naturalWidth)
        : (drawn?.offsetHeight ?? 0);
  return { ...format, altText: node.getAltText(), lockAspect, width, height, fill: "", shape: "" };
}

/** Change some of `node`'s format; a locked one's not at all. */
export function $changeFormat(
  editor: LexicalEditor,
  node: ObjectNode,
  { width, height, fill, shape, ...patch }: Partial<ObjectFormat>
): void {
  const now = $objectFormat(editor, node);
  if (now.locked) return;
  const sized = width !== undefined || height !== undefined;
  const across = Math.max(1, Math.round(width ?? now.width));
  const down = Math.max(1, Math.round(height ?? now.height));
  if ($isShapeNode(node)) {
    if (sized) node.setSize(across, down);
    if (fill !== undefined) node.setFill(fill);
    if (shape !== undefined) node.setShape(shape);
    $setFormat(node, patch);
    return;
  }
  // Unlocked, it keeps the size it shows, not a height kept from before it
  // was cropped.
  if (sized || patch.lockAspect === false) node.setWidthAndHeight(across, down);
  const { altText, ...rest } = patch;
  if (altText !== undefined) node.setAltText(altText);
  $setFormat(node, rest);
}
