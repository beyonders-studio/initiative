/**
 * The margin beside a document's text: a card for each suggestion, level with
 * its words, saying who made it, when and what it does, with Accept and
 * Reject, and whatever the host shows under it (its conversation).
 *
 * Where the page is too narrow for a margin, a suggestion tapped in the text
 * opens its card in a sheet instead.
 */

import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { CheckIcon, XIcon } from "lucide-react";
import { type ReactNode, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { formatDateTime } from "@/ui/lib/formatDate";
import { listFormat } from "@/ui/lib/intl";
import { atLeast, useRegionWidthClass } from "@/ui/lib/useWidthClass";
import { cn } from "@/ui/lib/utils";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/ui/sheet";

import type { SuggestionSummary } from "./suggestion";
import { useSuggestions } from "./use-suggestions";

/** Room between two cards. */
const GAP = 8;

export interface SuggestionMarginProps {
  /** Who made a suggestion, drawn as the host draws a person. */
  person: (userId: number) => ReactNode;
  /** What goes under a card: the suggestion's conversation. `open` while it
   *  is the one picked, which is when there is room to answer in it. */
  conversation?: (suggestion: SuggestionSummary, open: boolean) => ReactNode;
}

/** What a suggestion does, a line for each part of it. */
function useDescribe() {
  const { t, i18n } = useTranslation("editor");
  const formats = (list: readonly string[]) =>
    listFormat(i18n.language).format(list.map((format) => t(format as "bold").toLowerCase()));
  return (suggestion: SuggestionSummary): string[] => {
    const lines: string[] = [];
    const inserted = suggestion.inserted.replace(/\n/g, " ↵ ").trim();
    const deleted = suggestion.deleted.replace(/\n/g, " ↵ ").trim();
    if (inserted && deleted) lines.push(t("suggestions.replace", { deleted, inserted }));
    else if (inserted) lines.push(t("suggestions.add", { words: inserted }));
    else if (deleted) lines.push(t("suggestions.delete", { words: deleted }));
    if (suggestion.formatsOn.length > 0) {
      lines.push(t("suggestions.formatOn", { formats: formats(suggestion.formatsOn) }));
    }
    if (suggestion.formatsOff.length > 0) {
      lines.push(t("suggestions.formatOff", { formats: formats(suggestion.formatsOff) }));
    }
    if (suggestion.splits) lines.push(t("suggestions.newParagraph"));
    if (suggestion.joins) lines.push(t("suggestions.joinParagraphs"));
    return lines;
  };
}

/** One suggestion's card. */
function SuggestionCard({
  suggestion,
  chosen,
  person,
  conversation,
  className,
  style,
  cardRef,
}: SuggestionMarginProps & {
  suggestion: SuggestionSummary;
  chosen: boolean;
  className?: string;
  style?: React.CSSProperties;
  cardRef?: (element: HTMLElement | null) => void;
}) {
  const { t } = useTranslation("editor");
  const describe = useDescribe();
  const { choose, accept, reject, canSettle } = useSuggestions();
  return (
    <div
      ref={cardRef}
      data-suggestion-card={suggestion.id}
      className={cn(
        "flex flex-col gap-2 rounded-lg border bg-card p-3 text-sm shadow-sm transition-shadow",
        chosen && "shadow-md ring-2 ring-ring/40",
        className
      )}
      style={style}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 flex-col">
          {person(suggestion.by)}
          <span className="text-muted-foreground text-xs">{formatDateTime(suggestion.at)}</span>
        </div>
        {canSettle ? (
          <div className="flex shrink-0 gap-1">
            <Button
              type="button"
              size="icon"
              variant="ghost"
              className="size-7"
              aria-label={t("suggestions.accept")}
              title={t("suggestions.accept")}
              onClick={() => accept(suggestion.id)}
            >
              <CheckIcon className="size-4" />
            </Button>
            <Button
              type="button"
              size="icon"
              variant="ghost"
              className="size-7"
              aria-label={t("suggestions.reject")}
              title={t("suggestions.reject")}
              onClick={() => reject(suggestion.id)}
            >
              <XIcon className="size-4" />
            </Button>
          </div>
        ) : null}
      </div>
      {/* Choosing it selects its words in the text. */}
      <button
        type="button"
        className="flex flex-col gap-0.5 break-words text-start"
        onClick={() => choose(suggestion.id)}
      >
        {describe(suggestion).map((line) => (
          <span key={line}>{line}</span>
        ))}
      </button>
      {conversation?.(suggestion, chosen)}
    </div>
  );
}

/** The column of cards, each as level with its words as the ones above it
 *  allow. */
function MarginColumn(props: SuggestionMarginProps) {
  const [editor] = useLexicalComposerContext();
  const { list, chosen } = useSuggestions();
  const columnRef = useRef<HTMLDivElement>(null);
  const cards = useRef(new Map<string, HTMLElement>());
  const [tops, setTops] = useState<Record<string, number>>({});

  const layout = useCallback(() => {
    const column = columnRef.current;
    if (column === null) return;
    const origin = column.getBoundingClientRect().top;
    const next: Record<string, number> = {};
    let floor = 0;
    for (const suggestion of list) {
      const words = editor.getElementByKey(suggestion.key);
      const wanted = words ? words.getBoundingClientRect().top - origin : floor;
      const top = Math.max(wanted, floor);
      next[suggestion.id] = top;
      floor = top + (cards.current.get(suggestion.id)?.offsetHeight ?? 0) + GAP;
    }
    setTops((previous) => (JSON.stringify(previous) === JSON.stringify(next) ? previous : next));
  }, [editor, list]);

  useLayoutEffect(layout, [layout, chosen]);
  useEffect(() => {
    const root = editor.getRootElement();
    if (root === null || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(layout);
    observer.observe(root);
    for (const card of cards.current.values()) observer.observe(card);
    return () => observer.disconnect();
  }, [editor, layout]);

  return (
    <div ref={columnRef} className="relative w-72 shrink-0">
      {list.map((suggestion) => (
        <SuggestionCard
          key={suggestion.id}
          {...props}
          suggestion={suggestion}
          chosen={suggestion.id === chosen}
          className="absolute inset-x-2"
          style={{ top: tops[suggestion.id] ?? 0 }}
          cardRef={(element) => {
            if (element) cards.current.set(suggestion.id, element);
            else cards.current.delete(suggestion.id);
          }}
        />
      ))}
    </div>
  );
}

/** A tapped suggestion's card, in a sheet, where there is no margin. */
function MarginSheet(props: SuggestionMarginProps) {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const { list } = useSuggestions();
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => {
    const root = editor.getRootElement();
    if (root === null) return;
    const onClick = (event: MouseEvent) => {
      const marked = (event.target as HTMLElement).closest<HTMLElement>("[data-suggestion]");
      if (marked?.dataset.suggestion) setOpen(marked.dataset.suggestion);
    };
    root.addEventListener("click", onClick);
    return () => root.removeEventListener("click", onClick);
  }, [editor]);
  const suggestion = list.find((entry) => entry.id === open);
  return (
    <Sheet open={suggestion !== undefined} onOpenChange={(next) => !next && setOpen(null)}>
      <SheetContent side="bottom">
        <SheetHeader>
          <SheetTitle>{t("suggestions.margin")}</SheetTitle>
        </SheetHeader>
        {suggestion ? (
          <SuggestionCard {...props} suggestion={suggestion} chosen className="m-4 mt-0" />
        ) : null}
      </SheetContent>
    </Sheet>
  );
}

/**
 * The suggestions beside the text, while the document shows them: a column
 * of cards where the page is wide enough, else a sheet a tapped suggestion
 * opens.
 */
export function SuggestionMargin(props: SuggestionMarginProps) {
  const { list, mode } = useSuggestions();
  const sentinel = useRef<HTMLSpanElement>(null);
  const [row, setRow] = useState<HTMLElement | null>(null);
  // The row it sits in, the text and the margin together, is what it measures.
  useEffect(() => setRow(sentinel.current?.parentElement ?? null), []);
  const wide = atLeast(useRegionWidthClass(row), "md");
  return (
    <>
      <span aria-hidden className="hidden" ref={sentinel} />
      {mode === "viewing" || list.length === 0 ? null : wide ? (
        <MarginColumn {...props} />
      ) : (
        <MarginSheet {...props} />
      )}
    </>
  );
}
