import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { useSignalValue } from "@lexical/react/useExtensionSignalValue";
import {
  CheckCheckIcon,
  ChevronDownIcon,
  EyeIcon,
  type LucideIcon,
  PencilIcon,
  PencilLineIcon,
  XIcon,
} from "lucide-react";
import { type ReactNode, useEffect } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { OverflowMenuItem } from "@/ui/overflow-toolbar";
import { Toggle } from "@/ui/toggle";

import { type SuggestionMode, SuggestionsExtension } from "./suggestions-extension";
import { useSuggestions } from "./use-suggestions";

/** What a page tells its editor about suggesting in it. */
export interface EditorSuggestions {
  /** Who is writing, by user id: what they suggest is theirs. */
  by: number;
  /** Whether they may suggest: Suggesting lives in the live document. */
  canSuggest: boolean;
}

/** Keeps the editor's suggestion state in step with the page: a reader sees
 *  the document as it stands, and Suggesting closes where it cannot be. */
export function SuggestionsPlugin({
  by,
  canSuggest,
  readOnly,
}: EditorSuggestions & { readOnly: boolean }) {
  const { output } = useExtensionDependency(SuggestionsExtension);
  useEffect(() => {
    output.by.value = by;
    output.canSuggest.value = canSuggest && !readOnly;
    const mode = output.mode.peek();
    if (readOnly) output.mode.value = "viewing";
    else if (mode === "suggesting" && !canSuggest) output.mode.value = "editing";
  }, [output, by, canSuggest, readOnly]);
  // Back to editing once the page can be edited again.
  useEffect(() => {
    if (!readOnly) output.mode.value = "editing";
  }, [output, readOnly]);
  return null;
}

const MODES: ReadonlyArray<{ mode: SuggestionMode; icon: LucideIcon }> = [
  { mode: "editing", icon: PencilIcon },
  { mode: "suggesting", icon: PencilLineIcon },
  { mode: "viewing", icon: EyeIcon },
];

/** The toolbar's switch between Editing, Suggesting and Viewing, with
 *  accepting or rejecting every suggestion at once. */
export function SuggestionModeMenu() {
  const { t } = useTranslation("editor");
  const { mode, setMode, canSuggest, canSettle, list, acceptAll, rejectAll } = useSuggestions();
  const Current = MODES.find((entry) => entry.mode === mode)?.icon ?? PencilIcon;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="outline"
          size="sm"
          aria-label={t("suggestions.mode", { mode: t(`suggestions.modes.${mode}`) })}
        >
          <Current className="size-4" />
          <span className="hidden sm:inline">{t(`suggestions.modes.${mode}`)}</span>
          <ChevronDownIcon className="size-3 opacity-60" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-64">
        <DropdownMenuRadioGroup
          value={mode}
          onValueChange={(value) => setMode(value as SuggestionMode)}
        >
          {MODES.map(({ mode: entry, icon: Icon }) => (
            <DropdownMenuRadioItem
              key={entry}
              value={entry}
              disabled={entry === "suggesting" && !canSuggest}
            >
              <Icon className="size-4" />
              <span className="flex flex-col">
                <span>{t(`suggestions.modes.${entry}`)}</span>
                <span className="text-muted-foreground text-xs">
                  {entry === "suggesting" && !canSuggest
                    ? t("suggestions.needsLive")
                    : t(`suggestions.hints.${entry}`)}
                </span>
              </span>
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
        {canSettle && list.length > 0 ? (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={acceptAll}>
              <CheckCheckIcon className="size-4" />
              {t("suggestions.acceptAll")}
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={rejectAll}>
              <XIcon className="size-4" />
              {t("suggestions.rejectAll")}
            </DropdownMenuItem>
          </>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** Whether Viewing shows the suggestions, for editors and readers alike: the
 *  toolbar's control, and its entry once the toolbar has shed it. */
function useShown() {
  const { output } = useExtensionDependency(SuggestionsExtension);
  const shown = useSignalValue(output.shown);
  return [shown, (next: boolean) => (output.shown.value = next)] as const;
}

export function ShowSuggestionsToggle() {
  const { t } = useTranslation("editor");
  const [shown, setShown] = useShown();
  return (
    <Toggle variant="outline" size="sm" pressed={shown} onPressedChange={setShown}>
      <PencilLineIcon />
      {t("suggestions.show")}
    </Toggle>
  );
}

export function ShowSuggestionsMenuItem() {
  const { t } = useTranslation("editor");
  const [shown, setShown] = useShown();
  return (
    <OverflowMenuItem onSelect={() => setShown(!shown)} className={shown ? "bg-accent" : ""}>
      <PencilLineIcon />
      <span>{t("suggestions.show")}</span>
    </OverflowMenuItem>
  );
}

/** Its children only while the document holds suggestions, or, `none`, only
 *  while it holds none. */
export function IfSuggestions({ none = false, children }: { none?: boolean; children: ReactNode }) {
  const { list } = useSuggestions();
  return list.length > 0 !== none ? children : null;
}
