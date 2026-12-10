import { ChevronDown, ChevronUp, X } from "lucide-react";
import { type KeyboardEvent, useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { Checkbox } from "@/ui/checkbox";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";

/** A switch on how the query matches, such as Match case. */
export interface FindToggle {
  id: string;
  label: string;
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
}

interface FindBarProps {
  query: string;
  replacement: string;
  toggles: readonly FindToggle[];
  /** How many places match, and which one the cursor is on (1-based, 0 when
   *  the cursor isn't on a match). */
  matchCount: number;
  matchIndex: number;
  /** Whether the replace half is offered. */
  canReplace: boolean;
  /** Changes each time the bar is asked for again while open, to take focus
   *  back to the query. */
  focusKey?: number;
  onQueryChange: (value: string) => void;
  onReplacementChange: (value: string) => void;
  onStep: (delta: 1 | -1) => void;
  onReplace: () => void;
  onReplaceAll: () => void;
  onClose: () => void;
}

/**
 * The find-and-replace strip, pinned under a spreadsheet's formula bar or a
 * document's toolbar.
 *
 * Deliberately not a dialog: the point of a find is watching the page move
 * underneath it, which a modal would cover and a modal's focus trap would
 * fight. Enter steps to the next match and Escape closes, so the whole
 * thing is usable without the mouse leaving the query field.
 */
export const FindBar = ({
  query,
  replacement,
  toggles,
  matchCount,
  matchIndex,
  canReplace,
  focusKey,
  onQueryChange,
  onReplacementChange,
  onStep,
  onReplace,
  onReplaceAll,
  onClose,
}: FindBarProps) => {
  const { t } = useTranslation("ui");
  const queryRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    queryRef.current?.focus();
    queryRef.current?.select();
  }, [focusKey]);

  const handleKeyDown = (e: KeyboardEvent<HTMLElement>) => {
    if (e.key === "Enter") {
      e.preventDefault();
      onStep(e.shiftKey ? -1 : 1);
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      onClose();
    }
  };

  const status =
    query === ""
      ? ""
      : matchCount === 0
        ? t("find.noMatches")
        : t("find.position", { index: matchIndex, count: matchCount });

  return (
    <div
      className="flex shrink-0 flex-wrap items-center gap-2 border-border border-b bg-muted/20 px-3 py-2"
      onKeyDown={handleKeyDown}
    >
      <Input
        ref={queryRef}
        value={query}
        onChange={(e) => onQueryChange(e.target.value)}
        placeholder={t("find.searchPlaceholder")}
        aria-label={t("find.searchPlaceholder")}
        className="h-8 w-44"
      />
      <span className="min-w-24 text-muted-foreground text-xs" aria-live="polite">
        {status}
      </span>
      <Button
        type="button"
        size="icon-sm"
        variant="ghost"
        onClick={() => onStep(-1)}
        disabled={matchCount === 0}
        aria-label={t("find.previous")}
        title={t("find.previous")}
      >
        <ChevronUp className="h-4 w-4" />
      </Button>
      <Button
        type="button"
        size="icon-sm"
        variant="ghost"
        onClick={() => onStep(1)}
        disabled={matchCount === 0}
        aria-label={t("find.next")}
        title={t("find.next")}
      >
        <ChevronDown className="h-4 w-4" />
      </Button>

      {canReplace && (
        <>
          <Input
            value={replacement}
            onChange={(e) => onReplacementChange(e.target.value)}
            placeholder={t("find.replacePlaceholder")}
            aria-label={t("find.replacePlaceholder")}
            className="h-8 w-44"
          />
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={onReplace}
            disabled={matchCount === 0}
          >
            {t("find.replace")}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={onReplaceAll}
            disabled={matchCount === 0}
          >
            {t("find.replaceAll")}
          </Button>
        </>
      )}

      {toggles.map((toggle) => (
        <Label key={toggle.id} className="flex items-center gap-1.5 text-xs">
          <Checkbox
            checked={toggle.checked}
            onCheckedChange={(v) => toggle.onCheckedChange(v === true)}
          />
          {toggle.label}
        </Label>
      ))}

      <Button
        type="button"
        size="icon-sm"
        variant="ghost"
        className="ml-auto"
        onClick={onClose}
        aria-label={t("close")}
        title={t("close")}
      >
        <X className="h-4 w-4" />
      </Button>
    </div>
  );
};
