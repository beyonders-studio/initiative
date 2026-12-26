import {
  DndContext,
  type DragMoveEvent,
  DragOverlay,
  type DragStartEvent,
  type KeyboardCoordinateGetter,
  useDraggable,
} from "@dnd-kit/core";
import { Link } from "@tanstack/react-router";
import { CircleChevronRight, Home } from "lucide-react";
import { createContext, type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  SearchEntityType,
  Tool,
  type WikiPageHeading,
  WikiPageKind,
  WikiPageOrder,
  type WikiPageSummary,
} from "@/api/generated/initiativeAPI.schemas";
import { UnreadDot } from "@/components/notifications/UnreadDot";
import { SidebarMenu, SidebarMenuButton, SidebarMenuItem } from "@/components/sidebar/sidebar";
import { useUnreadTree } from "@/hooks/useUnreadTree";
import { Button } from "@/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/ui/collapsible";
import { ContextMenuArea } from "@/ui/context-menu";
import { colorCss } from "@/ui/lib/colors";
import { fileIcon } from "@/ui/lib/fileIcon";
import { useDragSensors } from "@/ui/lib/useDragSensors";
import { useMoveTransition } from "@/ui/lib/useMoveTransition";
import { cn } from "@/ui/lib/utils";

/** Set while a row's menu (`renderRowMenu`) is drawn as its right-click
 *  menu, rather than as the control at the row's end. */
export const AsRightClickMenu = createContext(false);

/**
 * What names a row in a drag.
 *
 * Not the id: a page and a borrowed file are different rows of the same
 * list and can both be number 11, so the kind goes in the name — otherwise a
 * drag on one marks the other.
 */
const rowKey = (row: Pick<WikiPageSummary, "id" | "kind">) => `${row.kind}:${row.id}`;

/** The rows filed in each place, in the order they arrived — which is the
 *  order the server sent, and therefore reading order. */
const fileRows = (pages: readonly WikiPageSummary[]) => {
  const byParent = new Map<number | null, WikiPageSummary[]>();
  for (const page of pages) {
    const parent = page.parent_page_id ?? null;
    const group = byParent.get(parent);
    if (group) group.push(page);
    else byParent.set(parent, [page]);
  }
  return byParent;
};

/** Where each row is: what it is filed under, and its place in reading order. */
const rowPlaces = (pages: readonly WikiPageSummary[]) => {
  const filed = fileRows(pages);
  const places = new Map<string, string>();
  const visit = (parent: number | null) => {
    for (const row of filed.get(parent) ?? []) {
      places.set(rowKey(row), `${parent}:${places.size}`);
      if (row.kind === WikiPageKind.page) visit(row.id);
    }
  };
  visit(null);
  return places;
};

/** Where a dragged row would be filed: under `parent` (the top of the wiki
 *  when null), at `index` among what else is filed there. */
export interface Place {
  parent: number | null;
  index: number;
}

/** Where a row is drawn, from the tree's top left corner: its own line, and
 *  `end`, the bottom of everything open under it. */
export interface RowBox {
  top: number;
  bottom: number;
  end: number;
  left: number;
}

/** A place, and where the dragged row's top left corner would be drawn there. */
export type Spot = Place & { x: number; y: number };

/** How the server sorts a wiki's rows when nobody arranges them by hand. */
const SORTED: Partial<Record<WikiPageOrder, (a: WikiPageSummary, b: WikiPageSummary) => number>> = {
  [WikiPageOrder.title]: (a, b) => {
    const [x, y] = [a.title.toLowerCase(), b.title.toLowerCase()];
    return x < y ? -1 : x > y ? 1 : a.id - b.id;
  },
  [WikiPageOrder.recently_updated]: (a, b) =>
    Date.parse(b.updated_at) - Date.parse(a.updated_at) || b.id - a.id,
};

/**
 * Every place a dragged row may be filed, and where it would be drawn there,
 * top to bottom.
 *
 * At the top of the wiki or under any page in view, but not under the dragged
 * row or anything filed under it: that would take the branch out of the wiki,
 * and the server refuses it too. A borrowed file is filed like a page but
 * holds nothing. An open page offers each gap between what is filed under it;
 * a closed one, the end of it. A wiki sorted by title or by date offers one
 * place under each page, where the sort puts it.
 *
 * Where it would be drawn is worked out from the tree as it stood when the drag
 * began, so the places hold still while the tree makes room for the drag.
 */
export const placesFor = (
  dragged: WikiPageSummary,
  filed: ReadonlyMap<number | null, readonly WikiPageSummary[]>,
  boxes: ReadonlyMap<string, RowBox>,
  indent: number,
  order?: WikiPageOrder
): Spot[] => {
  const compare = order && SORTED[order];
  const own = boxes.get(rowKey(dragged));
  if (!own) return [];
  // Taken out of its place, the rows after it close up by its height.
  const drawnAt = (y: number) => (y > own.top ? y - (own.end - own.top) : y);
  const roots = filed.get(null) ?? [];
  const left = boxes.get(rowKey(roots[0] ?? dragged))?.left ?? 0;
  const spots: Spot[] = [];
  const visit = (parent: WikiPageSummary | null, depth: number) => {
    const rows = filed.get(parent?.id ?? null) ?? [];
    const others = rows.filter((row) => rowKey(row) !== rowKey(dragged));
    const box = parent ? boxes.get(rowKey(parent)) : undefined;
    if (parent && !box) return;
    const x = left + depth * indent;
    const place = (index: number, y: number) =>
      spots.push({ parent: parent?.id ?? null, index, x, y: drawnAt(y) });
    const sortedAt = compare && others.filter((row) => compare(row, dragged) < 0).length;
    if (box && box.end <= box.bottom) {
      place(sortedAt ?? others.length, box.bottom);
      return;
    }
    const topOf = (row?: WikiPageSummary) => row && boxes.get(rowKey(row))?.top;
    const end = box?.end ?? Math.max(...rows.map((row) => boxes.get(rowKey(row))?.end ?? 0));
    if (sortedAt !== undefined) place(sortedAt, topOf(others[sortedAt]) ?? end);
    else {
      others.forEach((row, index) => {
        const top = topOf(row);
        if (top !== undefined) place(index, top);
      });
      place(others.length, end);
    }
    for (const row of others) if (row.kind === WikiPageKind.page) visit(row, depth + 1);
  };
  visit(null, 0);
  return spots.sort((a, b) => a.y - b.y || a.x - b.x);
};

/** The spot nearest a point, from the tree's top left corner. */
const nearest = (spots: readonly Spot[], x: number, y: number) => {
  let best: Spot | undefined;
  for (const spot of spots) {
    if (!best || Math.hypot(spot.x - x, spot.y - y) < Math.hypot(best.x - x, best.y - y)) {
      best = spot;
    }
  }
  return best;
};

/**
 * The indent, and the line down it.
 *
 * One rule for every level, taken from the initiative section: a child list is
 * inset by `ml-3` and carries a `border-l` in the wiki's own colour. Depth
 * comes from the nesting and from nothing else.
 */
const BRANCH = "ml-3 space-y-0.5 border-l";

/** A heading, and the headings written under it. */
interface HeadingNode {
  heading: WikiPageHeading;
  children: HeadingNode[];
}

/**
 * A page's headings as a tree.
 *
 * The server sends them flat and in order; the nesting is inferred from the
 * levels alone. A shallower heading closes every deeper one still open, so a
 * page that starts at `h2` puts its `h2`s at the top level, and one that jumps
 * `h1` to `h3` files the `h3` under the `h1` rather than inventing an empty
 * `h2` to sit between them.
 */
export const buildHeadingTree = (headings: readonly WikiPageHeading[]): HeadingNode[] => {
  const roots: HeadingNode[] = [];
  const open: HeadingNode[] = [];

  for (const heading of headings) {
    const node: HeadingNode = { heading, children: [] };
    while (open.length > 0 && open[open.length - 1].heading.level >= heading.level) {
      open.pop();
    }
    const parent = open[open.length - 1];
    if (parent) parent.children.push(node);
    else roots.push(node);
    open.push(node);
  }
  return roots;
};

/**
 * One heading of a page.
 *
 * A link rather than a button: a heading has an address — its page, plus the
 * anchor the editor stamps on it when it renders — so it can be opened from a
 * page you are not currently on, and opened in a new tab like anything else.
 */
const WikiHeadingRow = ({
  node,
  href,
  hrefOf,
  accentColor,
}: {
  node: HeadingNode;
  href: string;
  hrefOf: (anchor: string) => string;
  accentColor?: string | null;
}) => (
  <SidebarMenuItem>
    <SidebarMenuButton asChild size="sm" className="min-w-0 text-muted-foreground">
      <Link to={hrefOf(node.heading.anchor)} className="min-w-0">
        <span className="min-w-0 flex-1 truncate text-left">{node.heading.text}</span>
      </Link>
    </SidebarMenuButton>
    {node.children.length > 0 ? (
      <div className={BRANCH} style={{ borderColor: colorCss(accentColor) }}>
        <SidebarMenu>
          {node.children.map((child) => (
            <WikiHeadingRow
              key={child.heading.anchor}
              node={child}
              href={href}
              hrefOf={hrefOf}
              accentColor={accentColor}
            />
          ))}
        </SidebarMenu>
      </div>
    ) : null}
  </SidebarMenuItem>
);

/**
 * One page, and — while you are reading it — what is on it.
 *
 * A wiki's pages do not nest: the structure of a wiki is the pages beside each
 * other and the headings inside each one. So a row's disclosure opens its
 * headings, which is the only thing a page contains.
 *
 * The parts are an initiative row's: the same chevron, the same guide line, and
 * a title that is a link because a page is an address.
 *
 * Declared at module scope rather than inside {@link WikiPageTree}: a component
 * defined during a render is a new type on every render, so React would remount
 * the list each time, and a drag in progress would lose the rows it is tracking.
 */
const WikiPageRow = ({
  page,
  active,
  isHome,
  href,
  draggable: draggableRows,
  receiving,
  open,
  onToggle,
  accentColor,
  rowMenu,
  children,
}: {
  page: WikiPageSummary;
  active: boolean;
  isHome: boolean;
  href: string;
  draggable: boolean;
  /** A drag would file a row under this one, while it is closed. */
  receiving: boolean;
  open: boolean;
  onToggle: () => void;
  accentColor?: string | null;
  rowMenu?: ReactNode;
  /** The rows for what is filed under this page. */
  children: ReactNode[];
}) => {
  const { t } = useTranslation(["wikis", "common"]);
  const unread = useUnreadTree();
  // Every page's headings come with the page, so a row is collapsible from the
  // moment it is drawn — nobody has to open a page to find out that it has
  // anything in it.
  const headings = useMemo(() => buildHeadingTree(page.headings), [page.headings]);
  // A row opens onto two different things: the pages filed under it, and the
  // headings written on it. Both are what is "inside" this page, so both sit
  // behind the one disclosure — the pages first, because they are places and
  // the headings are only parts of this one.
  const expandable = headings.length > 0 || children.length > 0;
  const isFile = page.kind === WikiPageKind.file;
  // A borrowed file is marked as the kind of file it is — a PDF, a
  // spreadsheet, a link to a design tool — the same mark it has everywhere.
  const { Icon: FileIcon, colorClass: fileColor } = fileIcon({
    file_type: page.file_type,
    smart_link_url: page.smart_link_url,
  });

  // Pages and borrowed files are one list, and one list is arranged as a
  // whole — so a file is dragged like anything else.
  const movable = draggableRows;
  const key = rowKey(page);
  const draggable = useDraggable({ id: key, disabled: !movable });

  return (
    <SidebarMenuItem>
      <Collapsible open={open} onOpenChange={onToggle}>
        <div
          ref={draggable.setNodeRef}
          data-move-key={key}
          data-menu-item={key}
          {...draggable.listeners}
          {...draggable.attributes}
          className={cn(
            "group/page flex min-w-0 items-center gap-1 rounded-md",
            movable && "cursor-grab active:cursor-grabbing",
            // Where a drag would put it: the tree has made room for it here.
            draggable.isDragging && "opacity-40",
            // Filed inside a closed row, it is out of sight, so the row says so.
            receiving && "ring-1 ring-primary ring-inset"
          )}
        >
          <div className="flex min-w-0 flex-1 items-center">
            {/* One column at the head of every row, saying what the row is and
                opening what is inside it. A page shows a disclosure; a
                file shows the tool it comes from, because that is the more
                useful of the two things to know about a row you did not write
                here — and it opens the headings all the same. */}
            {expandable ? (
              <CollapsibleTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-7 w-7 shrink-0"
                  aria-label={open ? t("pages.collapse") : t("pages.expand")}
                >
                  {isFile ? (
                    <FileIcon className={cn("size-4", fileColor)} />
                  ) : (
                    <CircleChevronRight
                      className={cn("h-4 w-4 transition-transform", open && "rotate-90")}
                      style={{ color: colorCss(accentColor) }}
                    />
                  )}
                </Button>
              </CollapsibleTrigger>
            ) : isFile ? (
              <span className="flex h-7 w-7 shrink-0 items-center justify-center">
                <span className="sr-only">{t("files.openFile")}</span>
                <FileIcon className={cn("size-4", fileColor)} aria-hidden />
              </span>
            ) : (
              <span className="h-7 w-7 shrink-0" />
            )}

            <SidebarMenuButton asChild size="sm" isActive={active} className="min-w-0 flex-1">
              <Link to={href} className="flex min-w-0 items-center gap-2" title={page.title}>
                {/* A draft reads as unfinished at a glance: only the people who
                    can write here are shown it at all. */}
                <span
                  className={cn(
                    "min-w-0 flex-1 truncate",
                    page.is_draft && "text-muted-foreground"
                  )}
                >
                  {page.title || t("common:untitled")}
                </span>
                {/* A borrowed file is read as the file it is. */}
                {unread.hasSubject(
                  page.community_id,
                  isFile ? Tool.file : SearchEntityType.wiki_page,
                  page.id
                ) ? (
                  <UnreadDot />
                ) : null}
                {page.is_draft ? (
                  <span className="shrink-0 rounded border px-1 text-3xs text-muted-foreground uppercase">
                    {t("pages.draft")}
                  </span>
                ) : null}
                {isHome ? (
                  <Home
                    className="size-3.5 shrink-0 text-muted-foreground"
                    aria-label={t("pages.isHome")}
                  />
                ) : null}
              </Link>
            </SidebarMenuButton>
          </div>

          {rowMenu}
        </div>

        {expandable ? (
          <CollapsibleContent className={BRANCH} style={{ borderColor: colorCss(accentColor) }}>
            <SidebarMenu>
              {headings.map((node) => (
                <WikiHeadingRow
                  key={node.heading.anchor}
                  node={node}
                  href={href}
                  hrefOf={(anchor) => `${href}#${anchor}`}
                  accentColor={accentColor}
                />
              ))}
              {children}
            </SidebarMenu>
          </CollapsibleContent>
        ) : null}
      </Collapsible>
    </SidebarMenuItem>
  );
};

interface WikiPageTreeProps {
  pages: WikiPageSummary[];
  /** Which page is open, so the list can mark it and show what is on it. */
  activePageId?: number | null;
  /** The wiki's chosen home page, marked so it reads as the way in. */
  homePageId?: number | null;
  /** The wiki's accent, so its branches read as its own the way an initiative's do. */
  accentColor?: string | null;
  /** How the wiki sorts its rows, so a drop is shown where the sort will put it. */
  pageOrder?: WikiPageOrder;
  /** Builds the link for a page. The list does not know the route shape. */
  hrefOf: (page: WikiPageSummary) => string;
  /**
   * What a row offers at its end — drawn by the caller, because what can be
   * done to a page is the caller's business and not this component's. A
   * right click or a long press on the row draws it again under
   * {@link AsRightClickMenu}, as the row's right-click menu.
   */
  renderRowMenu?: (page: WikiPageSummary) => ReactNode;
  /**
   * Where a dragged page was dropped: what it is now filed under, and its
   * index among what else is filed there. Settles once the move is answered;
   * until then the row is drawn where it was dropped. Omitted when the reader
   * may not write, which is also what makes rows undraggable.
   */
  onMove?: (
    page: WikiPageSummary,
    parentPageId: number | null,
    position: number
  ) => Promise<unknown>;
  /**
   * Which rows are open, where the caller is also drawing a control over them
   * — the open/close-all button. Omitted, the tree keeps its own.
   */
  expansion?: WikiTreeExpansion;
  className?: string;
}

/**
 * A wiki's pages, what is filed under each, and the headings written on them.
 *
 * Two structures meet in this one column. Pages file under pages, which is the
 * wiki's shape and lives in the table; the headings of a page are what is
 * written ON it, and live in its body. A row's disclosure opens both, pages
 * first — they are places, and a heading is only part of one.
 *
 * A dragged row is filed at the nearest place it may go — between rows, at the
 * end of an open page, or inside a closed one — and the tree makes room for it
 * there while it is dragged. The arrow keys step through the same places.
 *
 * Rows are links rather than buttons — a page is an address, and opening one in
 * a new tab is something people do with a handbook. The row is also the surface
 * you drag: the sensors want six pixels of travel first, so a click only ever
 * follows the link.
 */
/**
 * Which rows are open.
 *
 * Held in a hook of its own so a control BESIDE the tree — the open/close-all
 * button over the sidebar — can act on the same set the rows toggle. A tree
 * given none keeps its own, which is what every other caller wants.
 *
 * `openable` is every row that has something inside it: pages filed under it,
 * or headings written on it. Both are what a disclosure opens, so both count
 * towards "everything is open".
 */
export const useWikiTreeExpansion = (pages: readonly WikiPageSummary[]) => {
  // Closed is the default: this column is a list of pages, and a page's
  // headings are what you ask for once you are interested in that page. So
  // this records the pages somebody has deliberately opened.
  const [expanded, setExpanded] = useState<ReadonlySet<number>>(new Set());

  const openable = useMemo(() => {
    const parents = new Set(
      pages.map((page) => page.parent_page_id).filter((id): id is number => id != null)
    );
    return pages
      .filter((page) => parents.has(page.id) || page.headings.length > 0)
      .map((page) => page.id);
  }, [pages]);

  const allOpen = openable.length > 0 && openable.every((id) => expanded.has(id));

  return {
    expanded,
    setExpanded,
    /** Whether the button should offer to close rather than open. */
    allOpen,
    /** Nothing to open or close — the button has no work, so it is not shown. */
    isEmpty: openable.length === 0,
    toggleAll: () => setExpanded(allOpen ? new Set<number>() : new Set(openable)),
  };
};

export type WikiTreeExpansion = ReturnType<typeof useWikiTreeExpansion>;

export const WikiPageTree = ({
  pages,
  activePageId,
  homePageId,
  accentColor,
  pageOrder,
  hrefOf,
  renderRowMenu,
  onMove,
  expansion,
  className,
}: WikiPageTreeProps) => {
  const { t } = useTranslation(["wikis", "common"]);

  // A tree nobody is driving from outside keeps its own set. The hook runs
  // either way — it has to, being a hook — and the caller's wins.
  const own = useWikiTreeExpansion(pages);
  const { expanded, setExpanded } = expansion ?? own;
  const toggle = (id: number) =>
    setExpanded((previous) => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  // Arriving at a page that is filed inside something opens what it is filed
  // inside, so the column shows where you are rather than a closed row you
  // have to guess at. Only ever opened — what somebody opened for themselves
  // stays open — and only once per page, so collapsing a branch you are
  // standing in is allowed to hold.
  const revealed = useRef<number | null>(null);
  useEffect(() => {
    if (activePageId == null || revealed.current === activePageId) return;
    const active = pages.find((page) => page.id === activePageId);
    if (!active) return;
    revealed.current = activePageId;

    const byId = new Map(pages.map((page) => [page.id, page]));
    const ancestors: number[] = [];
    let parent = active.parent_page_id ?? null;
    while (parent !== null && !ancestors.includes(parent)) {
      ancestors.push(parent);
      parent = byId.get(parent)?.parent_page_id ?? null;
    }
    if (ancestors.length === 0) return;
    setExpanded((previous) => new Set([...previous, ...ancestors]));
    // `setExpanded` is a `useState` setter either way — its own or the
    // caller's — so naming it here costs nothing and keeps the rule honest.
  }, [activePageId, pages, setExpanded]);

  // A drag: the row, and the place it would be filed if dropped now. Kept
  // after the drop until the move is answered, so the row stays where it went.
  const [drag, setDrag] = useState<{ page: WikiPageSummary; place: Place | null } | null>(null);
  // A page somebody else moves, or a sorted wiki re-sorts, slides to its new place.
  const shownPages = useMoveTransition(pages, rowPlaces, drag === null);
  const filed = useMemo(() => fileRows(shownPages), [shownPages]);
  const tree = useRef<HTMLElement>(null);
  const spots = useRef<Spot[]>([]);

  // The arrow keys step from one place to the next, up or down the tree.
  const stepPlaces = useMemo<KeyboardCoordinateGetter>(
    () =>
      (event, { currentCoordinates }) => {
        const step = event.code === "ArrowDown" ? 1 : event.code === "ArrowUp" ? -1 : 0;
        const origin = tree.current?.getBoundingClientRect();
        if (!origin || step === 0) return undefined;
        event.preventDefault();
        const all = spots.current;
        const here = nearest(
          all,
          currentCoordinates.x - origin.left,
          currentCoordinates.y - origin.top
        );
        const next = all[here ? all.indexOf(here) + step : 0];
        return next ? { x: origin.left + next.x, y: origin.top + next.y } : undefined;
      },
    []
  );
  const sensors = useDragSensors({ keyboard: stepPlaces });

  const rowFor = (key: string | number | null) =>
    shownPages.find((candidate) => rowKey(candidate) === String(key)) ?? null;

  const onDragStart = ({ active }: DragStartEvent) => {
    const page = rowFor(active.id);
    const origin = tree.current?.getBoundingClientRect();
    if (!page || !origin || !tree.current) return;
    const boxes = new Map<string, RowBox>();
    for (const row of tree.current.querySelectorAll<HTMLElement>("[data-move-key]")) {
      const line = row.getBoundingClientRect();
      // The row's item holds what is open under it.
      const item = row.closest("li")?.getBoundingClientRect() ?? line;
      boxes.set(row.dataset.moveKey ?? "", {
        top: line.top - origin.top,
        bottom: line.bottom - origin.top,
        end: item.bottom - origin.top,
        left: line.left - origin.left,
      });
    }
    // A row under a page sits in by BRANCH's `ml-3` and its line.
    const indent =
      Number.parseFloat(getComputedStyle(document.documentElement).fontSize) * 0.75 + 1;
    spots.current = placesFor(page, filed, boxes, indent, pageOrder);
    setDrag({ page, place: null });
  };

  const onDragMove = ({ active }: DragMoveEvent) => {
    const moving = active.rect.current.translated;
    const origin = tree.current?.getBoundingClientRect();
    if (!moving || !origin) return;
    const spot = nearest(spots.current, moving.left - origin.left, moving.top - origin.top);
    if (!spot) return;
    setDrag((current) =>
      current && (current.place?.parent !== spot.parent || current.place?.index !== spot.index)
        ? { ...current, place: { parent: spot.parent, index: spot.index } }
        : current
    );
  };

  const onDragEnd = () => {
    const dropped = drag;
    const to = dropped?.place;
    const from = dropped?.page.parent_page_id ?? null;
    if (
      !onMove ||
      !dropped ||
      !to ||
      (to.parent === from && filed.get(from)?.indexOf(dropped.page) === to.index)
    ) {
      setDrag(null);
      return;
    }
    // Filed inside a closed page, it opens, so you see where it went.
    const { parent } = to;
    if (parent !== null) setExpanded((previous) => new Set([...previous, parent]));
    // A failed move is reported where it is written, and the tree goes back.
    onMove(dropped.page, parent, to.index)
      .catch(() => undefined)
      .finally(() => setDrag((current) => (current === dropped ? null : current)));
  };

  /** What is filed where, with the dragged row in the place it would go. */
  const shown = useMemo(() => {
    if (!drag?.place) return filed;
    const key = rowKey(drag.page);
    const next = new Map(
      [...filed].map(([parent, rows]) => [parent, rows.filter((row) => rowKey(row) !== key)])
    );
    const into = [...(next.get(drag.place.parent) ?? [])];
    into.splice(drag.place.index, 0, drag.page);
    next.set(drag.place.parent, into);
    return next;
  }, [filed, drag]);

  /** One row, and under it every row filed there. */
  const rowsUnder = (parent: number | null): ReactNode[] =>
    (shown.get(parent) ?? []).map((page) => (
      <WikiPageRow
        key={`${page.kind}:${page.id}`}
        page={page}
        active={page.id === activePageId}
        isHome={page.id === homePageId}
        href={hrefOf(page)}
        draggable={Boolean(onMove)}
        receiving={
          page.kind === WikiPageKind.page &&
          drag?.place?.parent === page.id &&
          !expanded.has(page.id)
        }
        open={expanded.has(page.id)}
        onToggle={() => toggle(page.id)}
        accentColor={accentColor}
        rowMenu={renderRowMenu?.(page)}
      >
        {/* Only a page has rows under it — a file's id can be a page's
            too, and must not collect that page's children. */}
        {page.kind === WikiPageKind.page ? rowsUnder(page.id) : []}
      </WikiPageRow>
    ));

  if (pages.length === 0) {
    return (
      <p className={cn("px-2 py-1.5 text-muted-foreground text-sm", className)}>
        {t("pages.empty")}
      </p>
    );
  }

  const drawn = (
    <nav ref={tree} className={className} aria-label={t("pages.title")}>
      <DndContext
        sensors={sensors}
        onDragStart={onDragStart}
        onDragMove={onDragMove}
        onDragEnd={onDragEnd}
        onDragCancel={() => setDrag(null)}
      >
        <SidebarMenu>{rowsUnder(null)}</SidebarMenu>
        <DragOverlay>
          {drag ? (
            <div className="flex h-7 items-center rounded-md bg-sidebar-accent pr-2 pl-8 text-sm shadow-md">
              <span className="truncate">{drag.page.title || t("common:untitled")}</span>
            </div>
          ) : null}
        </DragOverlay>
      </DndContext>
    </nav>
  );
  if (!renderRowMenu) return drawn;
  return (
    <ContextMenuArea
      menu={(key) => {
        const page = rowFor(key);
        return page ? (
          <AsRightClickMenu.Provider value>{renderRowMenu(page)}</AsRightClickMenu.Provider>
        ) : null;
      }}
    >
      {drawn}
    </ContextMenuArea>
  );
};
