import { ChevronDown, ChevronUp, Search, X } from "lucide-react";
import { type KeyboardEvent, useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { Input } from "@/ui/input";
import { cn } from "@/ui/lib/utils";

/** A switch on how the query matches, such as Match case. */
export interface FindToggle {
  id: string;
  label: string;
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
}

/** A find over a document or a sheet, which its surface runs. */
export interface Find {
  query: string;
  setQuery: (query: string) => void;
  replacement: string;
  setReplacement: (replacement: string) => void;
  toggles: readonly FindToggle[];
  /** How many places match, and which one the cursor is on (1-based, 0 when
   *  the cursor isn't on a match). */
  matchCount: number;
  matchIndex: number;
  step: (delta: 1 | -1) => void;
  replace: () => void;
  replaceAll: () => void;
  /** Whether Replace is open. */
  replacing: boolean;
  setReplacing: (replacing: boolean) => void;
  /** Goes up each time the find is asked for, which takes focus to it. */
  focusKey: number;
  ask: () => void;
}

/** Enter steps to the next match, with Shift to the one before, and Escape
 *  leaves the find. */
const onFindKey = (event: KeyboardEvent<HTMLElement>, find: Find, leave: () => void) => {
  if (event.key === "Enter") find.step(event.shiftKey ? -1 : 1);
  else if (event.key === "Escape") leave();
  else return;
  event.preventDefault();
  event.stopPropagation();
};

const leaveFind = (find: Find, onLeave: () => void) => {
  find.setQuery("");
  find.setReplacing(false);
  onLeave();
};

/**
 * The find box at the top of a document or a sheet: what is looked for, which
 * match the cursor is on, and how it matches, behind the magnifying glass.
 *
 * In the page rather than a dialog, since the point of a find is watching the
 * page move underneath it.
 */
export const FindField = ({
  find,
  onLeave,
  className,
}: {
  find: Find;
  onLeave: () => void;
  className?: string;
}) => {
  const { t } = useTranslation("ui");
  const fieldRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!find.focusKey) return;
    fieldRef.current?.focus();
    fieldRef.current?.select();
  }, [find.focusKey]);

  const leave = () => leaveFind(find, onLeave);
  const { matchCount } = find;

  return (
    <div
      role="search"
      className={cn(
        "flex h-8 items-center rounded-md border bg-background pr-0.5 focus-within:border-ring focus-within:ring-[3px] focus-within:ring-ring/50",
        className
      )}
    >
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className="h-7 gap-0.5 px-1.5 text-muted-foreground has-[>svg]:px-1.5"
            aria-label={t("find.options")}
            title={t("find.options")}
          >
            <Search />
            <ChevronDown className="size-3" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start">
          {find.toggles.map((toggle) => (
            <DropdownMenuCheckboxItem
              key={toggle.id}
              checked={toggle.checked}
              onCheckedChange={toggle.onCheckedChange}
            >
              {toggle.label}
            </DropdownMenuCheckboxItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
      <Input
        ref={fieldRef}
        value={find.query}
        onChange={(event) => find.setQuery(event.target.value)}
        onKeyDown={(event) => onFindKey(event, find, leave)}
        placeholder={t("find.searchPlaceholder")}
        aria-label={t("find.searchPlaceholder")}
        className="h-7 min-w-0 flex-1 border-0 px-1 shadow-none focus-visible:ring-0"
      />
      {find.query ? (
        <>
          <span
            className="shrink-0 px-1 text-muted-foreground text-xs tabular-nums"
            aria-live="polite"
          >
            {matchCount === 0
              ? t("find.noMatches")
              : t("find.position", { index: find.matchIndex, count: matchCount })}
          </span>
          {(
            [
              [-1, "find.previous", ChevronUp],
              [1, "find.next", ChevronDown],
            ] as const
          ).map(([delta, label, Icon]) => (
            <Button
              key={label}
              type="button"
              size="icon-sm"
              variant="ghost"
              className="size-6"
              onClick={() => find.step(delta)}
              disabled={matchCount === 0}
              aria-label={t(label)}
              title={t(label)}
            >
              <Icon />
            </Button>
          ))}
        </>
      ) : null}
      {find.query || find.replacing ? (
        <Button
          type="button"
          size="icon-sm"
          variant="ghost"
          className="size-6"
          onClick={leave}
          aria-label={t("close")}
          title={t("close")}
        >
          <X />
        </Button>
      ) : null}
    </div>
  );
};

/** Replace, under the ribbon while it is open: it writes over the match the
 *  find box is on, or over all of them. */
export const ReplaceBar = ({ find, onLeave }: { find: Find; onLeave: () => void }) => {
  const { t } = useTranslation("ui");
  if (!find.replacing) return null;
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-2 border-t px-3 py-2">
      <Input
        value={find.replacement}
        onChange={(event) => find.setReplacement(event.target.value)}
        onKeyDown={(event) => onFindKey(event, find, () => leaveFind(find, onLeave))}
        placeholder={t("find.replacePlaceholder")}
        aria-label={t("find.replacePlaceholder")}
        className="h-8 w-56"
      />
      {(
        [
          ["find.replace", find.replace],
          ["find.replaceAll", find.replaceAll],
        ] as const
      ).map(([label, run]) => (
        <Button
          key={label}
          type="button"
          size="sm"
          variant="outline"
          onClick={run}
          disabled={find.matchCount === 0}
        >
          {t(label)}
        </Button>
      ))}
      <Button
        type="button"
        size="icon-sm"
        variant="ghost"
        className="ml-auto"
        onClick={() => find.setReplacing(false)}
        aria-label={t("find.closeReplace")}
        title={t("find.closeReplace")}
      >
        <X />
      </Button>
    </div>
  );
};
