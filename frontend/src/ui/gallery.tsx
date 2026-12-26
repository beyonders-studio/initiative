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

export interface GalleryGroup<Item extends string> {
  id: string;
  label: string;
  items: Item[];
  /** The item its button in the jump row draws: its first, unless given. */
  sign?: Item;
}

/** A group's heading, or one line of its items. */
type Row<Item> = { group: string; label: string; items?: Item[] };

const ARROWS: Record<string, [lines: number, items: number]> = {
  ArrowLeft: [0, -1],
  ArrowRight: [0, 1],
  ArrowUp: [-1, 0],
  ArrowDown: [1, 0],
};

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
  const scroller = useRef<HTMLDivElement>(null);
  const [search, setSearch] = useState("");
  const [pointed, setPointed] = useState<Item | null>(value);
  // The group jumped to, until the list is moved by hand: the last ones are too
  // short to reach the top of it.
  const [jumped, setJumped] = useState<string | null>(null);
  const [kept] = useState(() => readRecent(recentKey));
  const query = search.trim();

  const recent = useMemo(() => {
    const offered = new Map<string, Item>(
      groups.flatMap(({ items }) => items.map((item) => [item, item]))
    );
    return kept.flatMap((item) => offered.get(item) ?? []).slice(0, RECENT_PLACES);
  }, [groups, kept]);

  const rows = groups.flatMap(({ id: group, label, items }): Row<Item>[] => {
    const found = query
      ? items.filter((item) =>
          finds ? finds(item, query) : commandFilter(nameOf(item), query) > 0
        )
      : items;
    if (found.length === 0) return [];
    const lines = Array.from({ length: Math.ceil(found.length / COLUMNS) }, (_, line) => ({
      group,
      label,
      items: found.slice(line * COLUMNS, (line + 1) * COLUMNS),
    }));
    return [{ group, label }, ...lines];
  });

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
  const active =
    pointed && (rowOf(pointed) >= 0 || recent.includes(pointed)) ? pointed : rows[1]?.items?.[0];
  const showing = jumped ?? rows[virtualizer.range?.startIndex ?? 0]?.group;

  const pick = (item: Item) => {
    remember(recentKey, item);
    onPick(item);
  };
  const move = (key: string) => {
    if (!active) return;
    const [down, across] = ARROWS[key];
    const lines = rows.flatMap(({ items }) => (items ? [items] : []));
    const line = lines.findIndex((items) => items.includes(active));
    const all = lines.flat();
    const beside = lines[line + down];
    const next = down
      ? beside?.[Math.min(lines[line]?.indexOf(active) ?? 0, beside.length - 1)]
      : all[all.indexOf(active) + across];
    if (!next) return;
    setPointed(next);
    setJumped(null);
    virtualizer.scrollToIndex(rowOf(next), { align: "auto" });
  };
  // A menu the gallery sits in would take these keys to move between its
  // entries, and typed letters to jump to one.
  const onListKey = (event: KeyboardEvent) => {
    if (event.key === "Enter" && active) pick(active);
    else if (event.key in ARROWS) move(event.key);
    else return;
    event.preventDefault();
    event.stopPropagation();
  };

  const cell = (item: Item) => ({
    type: "button" as const,
    "aria-label": nameOf(item),
    title: nameOf(item),
    onPointerMove: () => setPointed(item),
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
        value={search}
        onChange={(event) => {
          setSearch(event.target.value);
          setPointed(null);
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
                setPointed(items[0]);
                setJumped(group);
                virtualizer.scrollToIndex(
                  rows.findIndex((row) => row.group === group),
                  { align: "start" }
                );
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
              <button key={item} {...cell(item)} onFocus={() => setPointed(item)} />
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
          onWheel={() => setJumped(null)}
          onTouchMove={() => setJumped(null)}
          onPointerDown={() => setJumped(null)}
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
