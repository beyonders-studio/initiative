/**
 * Unicode's symbols and accented, Greek and Cyrillic letters, in its blocks and
 * order, with its names: Word's Symbol dialog, and a search over it.
 * `scripts/build_symbols.py` writes the data.
 */

import { useVirtualizer } from "@tanstack/react-virtual";
import { type KeyboardEvent, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { Input } from "@/ui/input";
import { RECENT_PLACES, readRecent, remember } from "@/ui/lib/recent";
import { cn } from "@/ui/lib/utils";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import blocksJson from "@/ui/symbols/blocks.json";

const RECENT_KEY = "initiative.recentSymbols";
const COLUMNS = 9;

type BlockId = keyof typeof blocksJson;
const BLOCKS = Object.entries(blocksJson) as [BlockId, Record<string, string>][];
const UNICODE_NAMES = new Map(BLOCKS.flatMap(([, symbols]) => Object.entries(symbols)));

/** CLDR's words for a symbol in a language: its name, then what else finds it. */
type LocalNames = Partial<Record<string, string[]>>;
const LOCAL_NAMES: Record<string, () => Promise<{ default: LocalNames }>> = {
  en: () => import("@/ui/symbols/names.en.json"),
  de: () => import("@/ui/symbols/names.de.json"),
  es: () => import("@/ui/symbols/names.es.json"),
  fr: () => import("@/ui/symbols/names.fr.json"),
};

const codeOf = (symbol: string) =>
  (symbol.codePointAt(0) ?? 0).toString(16).toUpperCase().padStart(4, "0");

/** Each word apart, with a space before it, so a search finds where one starts. */
const spaced = (text: string) => ` ${text.toLowerCase().replace(/[-\s]+/g, " ")}`;

type Row = { block: BlockId; symbols?: string[] };

const ARROWS: Record<string, [rows: number, columns: number]> = {
  ArrowLeft: [0, -1],
  ArrowRight: [0, 1],
  ArrowUp: [-1, 0],
  ArrowDown: [1, 0],
};

export const SymbolGallery = ({ onPick }: { onPick: (symbol: string) => void }) => {
  const { t, i18n } = useTranslation("ui");
  const id = useId();
  const scroller = useRef<HTMLDivElement>(null);
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState<string | null>(null);
  const [recent] = useState(() =>
    readRecent(RECENT_KEY)
      .filter((symbol) => UNICODE_NAMES.has(symbol))
      .slice(0, RECENT_PLACES)
  );

  // Unicode's names stand until a language's own arrive.
  const language = i18n.language.split("-")[0];
  const [local, setLocal] = useState<LocalNames>({});
  useEffect(() => {
    let live = true;
    (LOCAL_NAMES[language] ?? LOCAL_NAMES.en)()
      .then((names) => {
        if (live) setLocal(names.default);
      })
      .catch((error: unknown) => console.error(error));
    return () => {
      live = false;
    };
  }, [language]);
  const nameOf = (symbol: string) => {
    const name = language in LOCAL_NAMES && language !== "en" ? local[symbol]?.[0] : undefined;
    if (name) return name.charAt(0).toUpperCase() + name.slice(1);
    return (UNICODE_NAMES.get(symbol) ?? "").replace(/(?<![\w'])[a-z]/g, (letter) =>
      letter.toUpperCase()
    );
  };

  const words = useMemo(
    () =>
      new Map(
        [...UNICODE_NAMES].map(([symbol, name]) => [
          symbol,
          spaced([name, ...(local[symbol] ?? [])].join(" ")),
        ])
      ),
    [local]
  );
  const rows = useMemo(() => {
    const query = search.trim();
    const code = query.replace(/^u\+/i, "").toUpperCase().padStart(4, "0");
    const wanted = spaced(query).split(/(?= )/);
    const found = (symbol: string) =>
      !query ||
      symbol === query ||
      codeOf(symbol) === code ||
      wanted.every((word) => words.get(symbol)?.includes(word));
    return BLOCKS.flatMap(([block, names]): Row[] => {
      const symbols = Object.keys(names).filter(found);
      if (symbols.length === 0) return [];
      const lines = Array.from({ length: Math.ceil(symbols.length / COLUMNS) }, (_, line) => ({
        block,
        symbols: symbols.slice(line * COLUMNS, (line + 1) * COLUMNS),
      }));
      return [{ block }, ...lines];
    });
  }, [search, words]);

  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scroller.current,
    estimateSize: (index) => (rows[index].symbols ? 32 : 24),
    overscan: 4,
  });
  // The sizes above are by row, and a search changes which row is which.
  useEffect(() => {
    virtualizer.measure();
    virtualizer.scrollToOffset(0);
  }, [rows, virtualizer]);

  const rowOf = (symbol: string) => rows.findIndex(({ symbols }) => symbols?.includes(symbol));
  const active =
    picked && (rowOf(picked) >= 0 || recent.includes(picked)) ? picked : rows[1]?.symbols?.[0];
  // A search that shortens the list leaves the old range past its end until
  // the grid is measured again.
  const showing = (rows[virtualizer.range?.startIndex ?? 0] ?? rows[0])?.block;

  const pick = (symbol: string) => {
    remember(RECENT_KEY, symbol);
    onPick(symbol);
  };
  const onGridKey = (event: KeyboardEvent) => {
    if (event.key === "Enter" && active) {
      event.preventDefault();
      pick(active);
    }
    const step = ARROWS[event.key];
    if (!step || !active) return;
    event.preventDefault();
    const [down, across] = step;
    const lines = rows.flatMap(({ symbols }) => (symbols ? [symbols] : []));
    const line = lines.findIndex((symbols) => symbols.includes(active));
    const all = lines.flat();
    const next = down
      ? lines[line + down]?.[Math.min(lines[line].indexOf(active), lines[line + down].length - 1)]
      : all[all.indexOf(active) + across];
    if (!next) return;
    setPicked(next);
    virtualizer.scrollToIndex(rowOf(next), { align: "auto" });
  };

  const cell = (symbol: string) => ({
    type: "button" as const,
    "aria-label": nameOf(symbol),
    title: nameOf(symbol),
    onPointerMove: () => setPicked(symbol),
    onClick: () => pick(symbol),
    className: cn(
      "grid size-8 shrink-0 place-items-center rounded-sm text-lg leading-none outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
      symbol === active && "bg-accent"
    ),
    children: symbol,
  });

  return (
    <div className="mx-auto flex w-76 max-w-full flex-col gap-2">
      <Input
        value={search}
        onChange={(event) => {
          setSearch(event.target.value);
          setPicked(null);
        }}
        placeholder={t("symbols.find")}
        aria-label={t("symbols.find")}
        autoFocus
        onKeyDown={(event) => {
          if (event.key === "ArrowDown") {
            event.preventDefault();
            scroller.current?.focus();
          }
          if (event.key === "Enter") onGridKey(event);
        }}
      />
      {rows.length > 0 ? (
        <>
          <Select
            value={showing}
            onValueChange={(block) => {
              const heading = rows.findIndex((row) => row.block === block);
              setPicked(rows[heading + 1]?.symbols?.[0] ?? null);
              virtualizer.scrollToIndex(heading, { align: "start" });
            }}
          >
            <SelectTrigger aria-label={t("symbols.subset")}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {rows
                .filter(({ symbols }) => !symbols)
                .map(({ block }) => (
                  <SelectItem key={block} value={block}>
                    {t(`symbols.blocks.${block}`)}
                  </SelectItem>
                ))}
            </SelectContent>
          </Select>
          <div
            ref={scroller}
            role="listbox"
            tabIndex={0}
            aria-label={t("symbols.all")}
            aria-activedescendant={active && `${id}-${codeOf(active)}`}
            onKeyDown={onGridKey}
            className="h-64 overflow-y-auto rounded-sm border outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <div className="relative" style={{ height: virtualizer.getTotalSize() }}>
              {virtualizer.getVirtualItems().map(({ index, start, key }) => {
                const { block, symbols } = rows[index];
                return (
                  <div
                    key={key}
                    role="presentation"
                    className="absolute inset-x-0 flex"
                    style={{ top: start }}
                  >
                    {symbols ? (
                      symbols.map((symbol) => (
                        <button
                          key={symbol}
                          {...cell(symbol)}
                          id={`${id}-${codeOf(symbol)}`}
                          role="option"
                          aria-selected={symbol === active}
                          tabIndex={-1}
                        />
                      ))
                    ) : (
                      <p className="truncate px-2 pt-1.5 font-medium text-muted-foreground text-xs">
                        {t(`symbols.blocks.${block}`)}
                      </p>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        </>
      ) : (
        <p className="py-4 text-center text-muted-foreground text-sm">{t("symbols.noMatch")}</p>
      )}
      {recent.length > 0 && !search.trim() ? (
        <div role="group" aria-labelledby={`${id}-recent`}>
          <p id={`${id}-recent`} className="font-medium text-muted-foreground text-xs">
            {t("symbols.recent")}
          </p>
          <div className="flex">
            {recent.map((symbol) => (
              <button key={symbol} {...cell(symbol)} onFocus={() => setPicked(symbol)} />
            ))}
          </div>
        </div>
      ) : null}
      {active ? (
        <div className="flex h-12 items-center gap-3">
          <span aria-hidden className="grid size-10 shrink-0 place-items-center text-3xl">
            {active}
          </span>
          <div className="min-w-0 text-xs">
            <p className="line-clamp-2">{nameOf(active)}</p>
            <p className="text-muted-foreground">{t("symbols.code", { code: codeOf(active) })}</p>
          </div>
        </div>
      ) : null}
    </div>
  );
};
