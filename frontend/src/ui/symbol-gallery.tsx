/**
 * Unicode's symbols and accented, Greek and Cyrillic letters, in a `Gallery`,
 * found by name in the reader's language or by code.
 * `scripts/build_symbols.py` writes the data.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { Gallery } from "@/ui/gallery";
import groupsJson from "@/ui/symbols/groups.json";

type GroupId = keyof typeof groupsJson;
const GROUPS = Object.entries(groupsJson) as [GroupId, Record<string, string>][];
const UNICODE_NAMES = new Map(GROUPS.flatMap(([, symbols]) => Object.entries(symbols)));

/** What a group's button shows where its first letter reads as a Latin one. */
const SIGNS: Partial<Record<GroupId, string>> = { greek: "ω", cyrillic: "ж" };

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

export const SymbolGallery = ({ onPick }: { onPick: (symbol: string) => void }) => {
  const { t, i18n } = useTranslation("ui");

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
  const finds = useCallback(
    (symbol: string, query: string) =>
      // A symbol is also among the words that find others like it.
      UNICODE_NAMES.has(query)
        ? symbol === query
        : codeOf(symbol) === query.replace(/^u\+/i, "").toUpperCase().padStart(4, "0") ||
          spaced(query)
            .split(/(?= )/)
            .every((word) => words.get(symbol)?.includes(word)),
    [words]
  );
  const groups = useMemo(
    () =>
      GROUPS.map(([id, symbols]) => ({
        id,
        label: t(`symbols.groups.${id}`),
        items: Object.keys(symbols),
        sign: SIGNS[id],
      })),
    [t]
  );

  return (
    <Gallery
      groups={groups}
      recentKey="initiative.recentSymbols"
      words={{
        find: t("symbols.find"),
        noMatch: t("symbols.noMatch"),
        recent: t("gallery.recent"),
        all: t("symbols.all"),
        jump: t("gallery.jump"),
      }}
      nameOf={nameOf}
      draw={(symbol) => symbol}
      finds={finds}
      detail={(symbol) => (
        <div className="flex h-10 items-center gap-3 border-t pt-2">
          <span aria-hidden className="grid w-8 shrink-0 place-items-center text-2xl leading-none">
            {symbol}
          </span>
          <p className="line-clamp-2 min-w-0 flex-1 text-xs">{nameOf(symbol)}</p>
          <p
            className="shrink-0 text-muted-foreground text-xs"
            title={t("symbols.code", { code: codeOf(symbol) })}
          >
            {codeOf(symbol)}
          </p>
        </div>
      )}
      onPick={onPick}
    />
  );
};
