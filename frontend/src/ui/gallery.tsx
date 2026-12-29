/** A panel of small things to pick from, by group or by name: the preset
 *  shapes, and the symbols a document takes. */

import { useVirtualizer } from "@tanstack/react-virtual";
import {
  type KeyboardEvent,
  type ReactNode,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";

import { Input } from "@/ui/input";
import { commandFilter } from "@/ui/lib/fuzzyMatch";
import { RECENT_PLACES, readRecent, remember } from "@/ui/lib/recent";
import { useRovingFocus } from "@/ui/lib/rovingFocus";
import { cn } from "@/ui/lib/utils";

const COLUMNS = 10;
const LINE = 28;
const HEADING = 24;
/** The lines Page Up and Page Down move by: the list's height, less one. */
const PAGE = 8;

export interface GalleryGroup<Item extends string> {
  id: string;
  label: string;
  items: Item[];
  /** The item its button in the jump row draws: its first, unless given. */
  sign?: Item;
}

/** A group's heading, or one line of its items. */
type Row<Item> = { group: string; label: string; items?: Item[] };

/** How far each key moves through the list; Home and End, to its ends. */
const MOVES: Record<string, { lines?: number; items?: number }> = {
  ArrowLeft: { items: -1 },
  ArrowRight: { items: 1 },
  ArrowUp: { lines: -1 },
  ArrowDown: { lines: 1 },
  PageUp: { lines: -PAGE },
  PageDown: { lines: PAGE },
  Home: { items: Number.NEGATIVE_INFINITY },
  End: { items: Number.POSITIVE_INFINITY },
};

const clamp = (index: number, length: number) => Math.min(Math.max(index, 0), length - 1);

/**
 * A search, then, while nothing is searched for, a button to jump to each group
 * and the items picked here last (kept under `recentKey`), then every item
 * under its group's name, in one list, `value` marked. Only the list scrolls.
 * `finds` is the search, by name unless given; `detail` says more of the item
 * the pointer or the arrow keys are on. Keep `groups` and `finds` the same
 * between renders.
 */
export const Gallery = <Item extends string>({
  groups,
  value = null,
  recentKey,
  words,
  nameOf,
  draw,
  finds,
  detail,
  onPick,
}: {
  groups: GalleryGroup<Item>[];
  value?: Item | null;
  recentKey: string;
  words: { find: string; noMatch: string; recent: string; all: string; jump: string };
  nameOf: (item: Item) => string;
  draw: (item: Item) => ReactNode;
  finds?: (item: Item, query: string) => boolean;
  detail?: (item: Item) => ReactNode;
  onPick: (item: Item) => void;
}) => {
  const id = useId();
  const jumpRow = useRovingFocus<HTMLDivElement>();
  const recentRow = useRovingFocus<HTMLDivElement>();
  const searchBox = useRef<HTMLInputElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const [search, setSearch] = useState("");
  const [pointed, setPointed] = useState<Item | null>(value);
  // The group jumped to, until the list is moved by hand: the last ones are too
  // short to reach the top of it.
  const [jumped, setJumped] = useState<string | null>(null);
  // Scrolled by hand since an item was pointed at, which may leave it behind.
  const [scrolled, setScrolled] = useState(false);
  const [kept] = useState(() => readRecent(recentKey));
  const query = search.trim();

  const recent = useMemo(() => {
    const offered = new Map<string, Item>(
      groups.flatMap(({ items }) => items.map((item) => [item, item]))
    );
    return kept.flatMap((item) => offered.get(item) ?? []).slice(0, RECENT_PLACES);
  }, [groups, kept]);

  const matches = query
    ? groups
        .map((group) => ({
          ...group,
          items: group.items.filter((item) =>
            finds ? finds(item, query) : commandFilter(nameOf(item), query) > 0
          ),
        }))
        .filter(({ items }) => items.length > 0)
        // Enter picks the first match, so the plainest named leads: omega, not
        // a mathematical bold italic one.
        .map((group) => ({
          group,
          plainest: Math.min(...group.items.map((item) => nameOf(item).length)),
        }))
        .sort((one, other) => one.plainest - other.plainest)
        .map(({ group }) => group)
    : groups;
  const rows = matches.flatMap(({ id: group, label, items }): Row<Item>[] => [
    { group, label },
    ...Array.from({ length: Math.ceil(items.length / COLUMNS) }, (_, line) => ({
      group,
      label,
      items: items.slice(line * COLUMNS, (line + 1) * COLUMNS),
    })),
  ]);

  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scroller.current,
    estimateSize: (index) => (rows[index].items ? LINE : HEADING),
    overscan: 4,
  });
  // A search changes which row is a heading, and starts from its first match.
  useEffect(() => {
    virtualizer.measure();
    virtualizer.scrollToOffset(0);
  }, [query, virtualizer]);

  const rowOf = (item: Item) => rows.findIndex(({ items }) => items?.includes(item));
  const range = virtualizer.range;
  const inView = (index: number) =>
    range !== null && index >= range.startIndex && index <= range.endIndex;
  const active =
    pointed && rowOf(pointed) >= 0 && !(scrolled && !inView(rowOf(pointed)))
      ? pointed
      : rows.find(({ items }, index) => items && (!scrolled || index > (range?.startIndex ?? 0)))
          ?.items?.[0];
  const showing = jumped ?? rows[virtualizer.range?.startIndex ?? 0]?.group;

  const point = (item: Item) => {
    setPointed(item);
    setScrolled(false);
  };
  const scrollByHand = () => {
    setJumped(null);
    setScrolled(true);
  };
  const pick = (item: Item) => {
    remember(recentKey, item);
    onPick(item);
  };
  const move = (key: string) => {
    if (!active) return;
    const { lines: down, items: along = 0 } = MOVES[key];
    const lines = rows.flatMap(({ items }) => (items ? [items] : []));
    const line = lines.findIndex((items) => items.includes(active));
    // Up from the first line goes back to the search.
    if (key === "ArrowUp" && line === 0) return searchBox.current?.focus();
    const all = lines.flat();
    const beside = lines[clamp(line + (down ?? 0), lines.length)];
    const next = down
      ? beside[clamp(lines[line].indexOf(active), beside.length)]
      : all[clamp(all.indexOf(active) + along, all.length)];
    point(next);
    setJumped(null);
    virtualizer.scrollToIndex(rowOf(next), { align: "auto" });
  };
  // A menu the gallery sits in would take these keys to move between its
  // entries, and typed letters to jump to one.
  const onListKey = (event: KeyboardEvent) => {
    const { key } = event;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (key === "Enter" || key === " ") {
      if (active) pick(active);
    } else if (key in MOVES) {
      move(key);
    } else {
      // What is typed over the list goes on in the search.
      if (key.length === 1 || key === "Backspace") {
        searchBox.current?.focus();
        event.stopPropagation();
      }
      return;
    }
    event.preventDefault();
    event.stopPropagation();
  };

  const cell = (item: Item) => ({
    type: "button" as const,
    "aria-label": nameOf(item),
    title: nameOf(item),
    onPointerMove: () => point(item),
    onClick: () => pick(item),
    className: cn(
      "grid h-7 min-w-0 place-items-center rounded-sm text-base text-foreground leading-none outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
      item === active && "bg-accent",
      item === value && "bg-accent ring-2 ring-primary ring-inset"
    ),
    children: draw(item),
  });

  return (
    <div className="mx-auto flex w-72 max-w-full flex-col gap-2">
      <Input
        ref={searchBox}
        value={search}
        onChange={(event) => {
          setSearch(event.target.value);
          setPointed(null);
          setScrolled(false);
          setJumped(null);
        }}
        placeholder={words.find}
        aria-label={words.find}
        autoFocus
        onKeyDown={(event) => {
          if (event.key === "ArrowDown") {
            event.preventDefault();
            scroller.current?.focus();
          }
          if (event.key === "Enter") onListKey(event);
          if (event.key !== "Escape") event.stopPropagation();
        }}
      />
      {query ? null : (
        <div {...jumpRow.props} role="toolbar" aria-label={words.jump} className="flex border-b">
          {groups.map(({ id: group, label, items, sign = items[0] }) => (
            <button
              key={group}
              type="button"
              aria-label={label}
              title={label}
              aria-current={group === showing}
              onClick={() => {
                point(items[0]);
                setJumped(group);
                virtualizer.scrollToIndex(
                  rows.findIndex((row) => row.group === group),
                  { align: "start" }
                );
                scroller.current?.focus({ preventScroll: true });
              }}
              className={cn(
                "grid h-8 flex-1 place-items-center border-transparent border-b-2 text-base text-muted-foreground leading-none outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
                group === showing && "border-primary text-foreground"
              )}
            >
              {draw(sign)}
            </button>
          ))}
        </div>
      )}
      {recent.length > 0 && !query ? (
        <div role="group" aria-labelledby={`${id}-recent`} className="grid gap-1">
          <p id={`${id}-recent`} className="font-medium text-muted-foreground text-xs">
            {words.recent}
          </p>
          <div {...recentRow.props} className="grid grid-cols-10">
            {recent.map((item) => (
              <button key={item} {...cell(item)} onFocus={() => point(item)} />
            ))}
          </div>
        </div>
      ) : null}
      {rows.length > 0 ? (
        <div
          ref={scroller}
          role="listbox"
          tabIndex={0}
          aria-label={words.all}
          aria-activedescendant={active && `${id}-${active}`}
          onKeyDown={onListKey}
          onWheel={scrollByHand}
          onTouchMove={scrollByHand}
          onPointerDown={scrollByHand}
          className="max-h-64 overflow-y-auto rounded-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <div className="relative" style={{ height: virtualizer.getTotalSize() }}>
            {virtualizer.getVirtualItems().map(({ index, start, key }) => {
              const row = rows[index];
              if (!row) return null;
              return (
                <div
                  key={key}
                  role="presentation"
                  className="absolute inset-x-0"
                  style={{ top: start }}
                >
                  {row.items ? (
                    <div role="presentation" className="grid grid-cols-10">
                      {row.items.map((item) => (
                        <button
                          key={item}
                          {...cell(item)}
                          id={`${id}-${item}`}
                          role="option"
                          aria-selected={item === value}
                          tabIndex={-1}
                        />
                      ))}
                    </div>
                  ) : (
                    <p className="truncate pt-1.5 font-medium text-muted-foreground text-xs">
                      {row.label}
                    </p>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      ) : (
        <p className="py-4 text-center text-muted-foreground text-sm">{words.noMatch}</p>
      )}
      {detail && active ? detail(active) : null}
    </div>
  );
};
