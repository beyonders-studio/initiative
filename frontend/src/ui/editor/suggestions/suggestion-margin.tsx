/**
 * The margin beside a document's text: a card for each suggestion and each
 * comment on its words, level with them. A suggestion's says who made it,
 * when and what it does, with Accept and Reject; a comment's quotes its
 * words, with Resolve. Under either goes whatever the host shows (its
 * conversation).
 *
 * Where the page is too narrow for a margin, a suggestion or a comment
 * tapped in the text opens its card in a sheet instead.
 */

import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { COMMAND_PRIORITY_EDITOR, type NodeKey } from "lexical";
import { CheckIcon, RotateCcwIcon, XIcon } from "lucide-react";
import {
  type ReactNode,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { Card } from "@/ui/card";
import { useBlockTypeToBlockName } from "@/ui/editor/plugins/toolbar/block-format/block-format-data";
import { brandRoleOf, fontName } from "@/ui/fonts";
import { listFormat, numberFormat } from "@/ui/lib/intl";
import { atLeast, useRegionWidthClass } from "@/ui/lib/useWidthClass";
import { cn } from "@/ui/lib/utils";
import { RelativeTime } from "@/ui/relative-time";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/ui/sheet";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/ui/tooltip";

import {
  type LookChange,
  SUGGESTED_STYLES,
  type SuggestedFormat,
  type SuggestedStyle,
  type SuggestionSummary,
} from "./suggestion";
import { SHOW_CARD_COMMAND, SuggestionsExtension, type WordComment } from "./suggestions-extension";
import { useSuggestions } from "./use-suggestions";

/** What aligning a paragraph is called, by how it is kept. */
const ALIGNMENTS = {
  "": "alignLeft",
  left: "alignLeft",
  start: "alignLeft",
  center: "alignCenter",
  right: "alignRight",
  end: "alignRight",
  justify: "alignJustify",
} as const;

/** Room between two cards. */
const GAP = 8;

const NO_COMMENTS: ReadonlyMap<string, WordComment> = new Map();

interface CardProps {
  /** Who made a suggestion, drawn as the host draws a person. */
  person: (userId: number) => ReactNode;
  /** What goes under a card: its conversation, short until `open`, which it
   *  is while the card is the one picked. `words` come with a comment nothing
   *  has been said in yet: what its first words are about. */
  conversation?: (id: string, open: boolean, words?: string) => ReactNode;
  /** Resolves a comment on words, or reopens it. */
  onResolve?: (id: string, resolved: boolean) => void;
}

/** A card of the margin: a suggestion, or a comment on words. */
type Entry = { id: string; key: NodeKey | null } & (
  | { suggestion: SuggestionSummary }
  | {
      suggestion?: undefined;
      /** The words it is on, or was on (`key` is null) before they went. */
      words: string;
      resolved: boolean;
      /** Whether it can be resolved or reopened. */
      settles: boolean;
      /** Nothing has been said in it yet. */
      draft: boolean;
    }
);

type Margin = ReturnType<typeof useSuggestions>;

/** The margin's cards. The column sorts them by where their words are. */
const entriesOf = ({ list, comments }: Pick<Margin, "list" | "comments">): Entry[] => [
  ...list.map((suggestion) => ({ id: suggestion.id, key: suggestion.key, suggestion })),
  ...comments.map(({ comment, ...each }) => ({
    ...each,
    resolved: comment?.resolved ?? false,
    settles: comment?.settles ?? false,
    draft: comment === undefined,
  })),
];

/** What a suggestion does, a line for each part of it. */
function useDescribe() {
  const { t, i18n } = useTranslation(["editor", "ui"]);
  const formats = (list: readonly SuggestedFormat[]) =>
    listFormat(i18n.language).format(
      list.map((format) => t(format === "code" ? "suggestions.code" : format).toLowerCase())
    );
  const number = (value: number) =>
    numberFormat(i18n.resolvedLanguage ?? i18n.language).format(value);
  const fontOf = (family: string) => {
    const role = brandRoleOf(family);
    return role ? t(`ui:brandRole.${role}`) : fontName(family);
  };
  const styled = (style: SuggestedStyle, value: string): ReactNode => {
    if (value === "") return t(`suggestions.styleOff.${style}`);
    if (style === "font-family") return t("suggestions.font", { font: fontOf(value) });
    if (style === "font-size")
      return t("suggestions.size", { size: number(Number.parseFloat(value)) });
    return (
      <span className="inline-flex items-center gap-1.5">
        {t(`suggestions.styleOn.${style}`)}
        <span
          aria-hidden="true"
          className="size-3.5 rounded-sm border"
          style={{ backgroundColor: value }}
        />
      </span>
    );
  };
  const blockNames = useBlockTypeToBlockName();
  /** What a paragraph is changed to. */
  const looked = (look: LookChange): string => {
    const changed = (what: string, value?: string | null) =>
      t("suggestions.changed", { what, value: value ?? t("suggestions.default") });
    switch (look.key) {
      case "type":
        return t("suggestions.style", { style: blockNames[look.now ?? "paragraph"].label });
      case "align":
        return t(ALIGNMENTS[look.now ?? "left"]);
      case "indent":
      case "indentLeft":
      case "indentRight":
        return t((look.now ?? 0) > (look.was ?? 0) ? "indent" : "outdent");
      case "lineSpacing":
      case "spaceBefore":
      case "spaceAfter":
        return changed(t(`spacing.${look.key}`), look.now == null ? null : number(look.now));
      case "numberFormat":
        return changed(t("numberFormats.label"), look.now && t(`numberFormats.${look.now}`));
      case "bullet":
        return changed(
          t("bullets.label"),
          typeof look.now === "object" && look.now ? t("picture") : look.now
        );
      case "start":
        return changed(t("listStart.title"), String(look.now ?? 1));
    }
  };
  /** A kind of list says all there is to say of the list it is in. */
  const linesOf = (looks: readonly LookChange[]) => {
    const relisted = looks.some((look) => look.key === "type");
    const shown = looks.filter(
      ({ key }) => !relisted || !["indent", "start", "numberFormat", "bullet"].includes(key)
    );
    return [...new Set(shown.map(looked))];
  };
  /** Each line, under a name of its own. */
  return (suggestion: SuggestionSummary): [string, ReactNode][] => {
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
    lines.push(...linesOf(suggestion.looks));
    if (suggestion.splits) lines.push(t("suggestions.newParagraph"));
    if (suggestion.joins) lines.push(t("suggestions.joinParagraphs"));
    return [
      ...lines.map((line): [string, ReactNode] => [line, line]),
      ...SUGGESTED_STYLES.flatMap((style): [string, ReactNode][] => {
        const value = suggestion.styles[style];
        return value === undefined ? [] : [[style, styled(style, value)]];
      }),
    ];
  };
}

/** One thing a card's corner does: accepting, rejecting, resolving. */
function SettleButton({
  label,
  icon,
  onClick,
}: {
  label: string;
  icon: ReactNode;
  onClick: () => void;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button type="button" size="icon-sm" variant="ghost" aria-label={label} onClick={onClick}>
          {icon}
        </Button>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  );
}

/** One suggestion's card, or one comment's. */
function MarginCard({
  entry,
  margin,
  person,
  conversation,
  onResolve,
  className,
  style,
  cardRef,
}: CardProps & {
  entry: Entry;
  margin: Margin;
  className?: string;
  style?: React.CSSProperties;
  cardRef?: (element: HTMLElement | null) => void;
}) {
  const { t } = useTranslation("editor");
  const describe = useDescribe();
  const { choose, accept, reject, discard, canSettle } = margin;
  const { id, suggestion } = entry;
  const chosen = id === margin.chosen;
  const open = chosen || (!suggestion && entry.draft);
  // Choosing a card selects its words in the text. The words wrap, as a
  // button's one line would not let them.
  const picker =
    "-mx-2 h-auto min-w-0 flex-col items-start gap-0.5 whitespace-normal px-2 py-1 text-start font-normal";
  return (
    <Card
      ref={cardRef}
      data-suggestion-card={id}
      className={cn(
        "flex flex-col gap-2 p-3 text-sm transition-shadow",
        chosen && "shadow-md ring-2 ring-ring/40",
        className
      )}
      style={style}
    >
      <div className="flex items-start justify-between gap-2">
        {suggestion ? (
          <div className="flex min-w-0 flex-col gap-0.5">
            {person(suggestion.by)}
            <RelativeTime date={suggestion.at} className="text-muted-foreground text-xs" />
          </div>
        ) : (
          <Button type="button" variant="ghost" className={picker} onClick={() => choose(id)}>
            <span className="line-clamp-2 break-words text-muted-foreground italic">
              {t("wordComments.quote", { words: entry.words })}
            </span>
            {entry.key === null ? (
              <span className="text-muted-foreground text-xs">
                {t("wordComments.wordsDeleted")}
              </span>
            ) : null}
          </Button>
        )}
        {!canSettle ? null : suggestion ? (
          <div className="flex shrink-0">
            <SettleButton
              label={t("suggestions.accept")}
              icon={<CheckIcon />}
              onClick={() => accept(id)}
            />
            <SettleButton
              label={t("suggestions.reject")}
              icon={<XIcon />}
              onClick={() => reject(id)}
            />
          </div>
        ) : entry.draft ? (
          <SettleButton
            label={t("wordComments.discard")}
            icon={<XIcon />}
            onClick={() => discard(id)}
          />
        ) : onResolve && entry.settles ? (
          <SettleButton
            label={t(entry.resolved ? "wordComments.reopen" : "wordComments.resolve")}
            icon={entry.resolved ? <RotateCcwIcon /> : <CheckIcon />}
            onClick={() => onResolve(id, !entry.resolved)}
          />
        ) : null}
      </div>
      {suggestion ? (
        <Button type="button" variant="ghost" className={picker} onClick={() => choose(id)}>
          {describe(suggestion).map(([name, line]) => (
            <span key={name} className="break-words">
              {line}
            </span>
          ))}
        </Button>
      ) : null}
      {conversation?.(id, open, suggestion || !entry.draft ? undefined : entry.words)}
    </Card>
  );
}

/**
 * The column of cards. The one picked sits level with its words, and the
 * rest are as level with theirs as it and the cards between allow: the ones
 * before it stack up from it, the ones after it down. With none picked they
 * stack down from the top.
 */
function MarginColumn({ entries, margin, ...props }: CardProps & Listed) {
  const [editor] = useLexicalComposerContext();
  const { chosen } = margin;
  const columnRef = useRef<HTMLDivElement>(null);
  const cards = useRef(new Map<string, HTMLElement>());
  const [tops, setTops] = useState<Record<string, number>>({});
  const [height, setHeight] = useState(0);

  const layout = useCallback(() => {
    const column = columnRef.current;
    if (column === null) return;
    const origin = column.getBoundingClientRect().top;
    const placed = entries
      .map(({ id, key }) => ({
        id,
        words: key === null ? null : editor.getElementByKey(key),
        height: cards.current.get(id)?.offsetHeight ?? 0,
        top: 0,
      }))
      // In the order of the text, whichever kind each is; one with no words
      // left stays ahead of them all.
      .sort((a, b) =>
        a.words === null || b.words === null
          ? Number(a.words !== null) - Number(b.words !== null)
          : a.words === b.words
            ? 0
            : a.words.compareDocumentPosition(b.words) & Node.DOCUMENT_POSITION_PRECEDING
              ? 1
              : -1
      );
    const wanted = placed.map(({ words }) =>
      words ? words.getBoundingClientRect().top - origin : 0
    );
    const anchor = placed.findIndex(({ id, words }) => id === chosen && words !== null);
    for (let index = Math.max(anchor, 0); index < placed.length; index++) {
      const above = placed[index - 1];
      const floor = above && index !== anchor ? above.top + above.height + GAP : 0;
      placed[index].top = index === anchor ? wanted[index] : Math.max(wanted[index], floor);
    }
    for (let index = anchor - 1; index >= 0; index--) {
      const ceiling = placed[index + 1].top - placed[index].height - GAP;
      placed[index].top = Math.min(wanted[index], ceiling);
    }
    const next = Object.fromEntries(placed.map(({ id, top }) => [id, top]));
    setTops((previous) => (JSON.stringify(previous) === JSON.stringify(next) ? previous : next));
    const last = placed[placed.length - 1];
    setHeight(last ? last.top + last.height : 0);
  }, [editor, entries, chosen]);

  useLayoutEffect(layout, [layout]);
  // One whose words went has none to scroll to: its card is what is shown.
  const wordless = entries.some(({ id, key }) => id === chosen && key === null);
  useEffect(() => {
    if (wordless && chosen !== null) {
      cards.current.get(chosen)?.scrollIntoView({ block: "nearest" });
    }
  }, [wordless, chosen]);
  useEffect(() => {
    const root = editor.getRootElement();
    if (root === null || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(layout);
    observer.observe(root);
    for (const card of cards.current.values()) observer.observe(card);
    return () => observer.disconnect();
  }, [editor, layout]);

  return (
    // A card the picked one pushed above the page is cut off there, not
    // drawn over what is above the text.
    <div
      ref={columnRef}
      className="relative w-72 shrink-0 overflow-y-clip"
      style={{ minHeight: height }}
    >
      {[...entries]
        .sort((a, b) => (tops[a.id] ?? 0) - (tops[b.id] ?? 0))
        .map((entry) => (
          <MarginCard
            key={entry.id}
            {...props}
            entry={entry}
            margin={margin}
            className={cn(
              "absolute inset-x-2 transition-[top,box-shadow] motion-reduce:transition-none",
              tops[entry.id] === undefined && "invisible"
            )}
            style={{ top: tops[entry.id] ?? 0 }}
            cardRef={(element) => {
              if (element) cards.current.set(entry.id, element);
              else cards.current.delete(entry.id);
            }}
          />
        ))}
    </div>
  );
}

interface Listed {
  entries: Entry[];
  margin: Margin;
}

/** The cards of the suggestion and the comments on the words tapped, in a
 *  sheet, where there is no margin. A comment being started opens in it too,
 *  and one reached from Review. */
function MarginSheet({ entries, margin, ...props }: CardProps & Listed) {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const { drafting } = margin;
  const [open, setOpen] = useState<readonly string[]>([]);
  useEffect(() => {
    if (drafting !== null) setOpen([drafting]);
  }, [drafting]);
  useEffect(
    () =>
      editor.registerCommand(
        SHOW_CARD_COMMAND,
        (id) => {
          setOpen([id]);
          return true;
        },
        COMMAND_PRIORITY_EDITOR
      ),
    [editor]
  );
  useEffect(() => {
    const root = editor.getRootElement();
    if (root === null) return;
    const onClick = (event: MouseEvent) => {
      const marked = (event.target as HTMLElement).closest<HTMLElement>(
        "[data-suggestion], [data-comment]"
      );
      const { suggestion, comment } = marked?.dataset ?? {};
      const ids = [...(suggestion ? [suggestion] : []), ...(comment?.split(" ") ?? [])];
      if (ids.length > 0) setOpen(ids);
    };
    root.addEventListener("click", onClick);
    return () => root.removeEventListener("click", onClick);
  }, [editor]);
  const shown = entries.filter((each) => open.includes(each.id));
  return (
    <Sheet open={shown.length > 0} onOpenChange={(next) => !next && setOpen([])}>
      <SheetContent side="bottom">
        <SheetHeader>
          <SheetTitle>
            {t(
              shown.some((each) => each.suggestion) ? "suggestions.margin" : "wordComments.insert"
            )}
          </SheetTitle>
        </SheetHeader>
        {shown.map((entry) => (
          <MarginCard
            key={entry.id}
            {...props}
            entry={entry}
            margin={{ ...margin, chosen: entry.id }}
            className="m-4 mt-0"
          />
        ))}
      </SheetContent>
    </Sheet>
  );
}

/**
 * The suggestions and the comments beside the text, while the document shows
 * them: a column of cards where the row the text and the margin share is
 * wide enough, else a sheet a tap on marked words opens.
 *
 * `wordComments` is every conversation on words the reader may see, by the
 * id its words carry. The text draws the words of those, and no others.
 */
export function SuggestionMargin({
  row,
  wordComments = NO_COMMENTS,
  ...props
}: CardProps & { row: HTMLElement | null; wordComments?: ReadonlyMap<string, WordComment> }) {
  const { output } = useExtensionDependency(SuggestionsExtension);
  useEffect(() => {
    output.wordComments.value = wordComments;
    // Something was said in the one being started: it is a conversation now.
    const draft = output.drafting.peek();
    if (draft !== null && wordComments.has(draft)) output.drafting.value = null;
  }, [output, wordComments]);
  const margin = useSuggestions();
  const { list, comments } = margin;
  const entries = useMemo(() => entriesOf({ list, comments }), [list, comments]);
  const wide = atLeast(useRegionWidthClass(row), "md");
  if (margin.hidden || entries.length === 0) return null;
  const Shown = wide ? MarginColumn : MarginSheet;
  return <Shown {...props} entries={entries} margin={margin} />;
}
