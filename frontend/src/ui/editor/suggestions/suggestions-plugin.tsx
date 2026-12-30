import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { useSignalValue } from "@lexical/react/useExtensionSignalValue";
import {
  CheckCheckIcon,
  ChevronDownIcon,
  MessageSquareCheckIcon,
  PencilLineIcon,
  XIcon,
} from "lucide-react";
import { type ReactNode, useEffect } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { Toggle } from "@/ui/toggle";

import { MODE_ICONS, modeVariant } from "./mode-switch";
import { type SuggestionMode, SuggestionsExtension } from "./suggestions-extension";
import { useSuggestions } from "./use-suggestions";

/** What a page tells its editor about suggesting in it. */
export interface EditorSuggestions {
  /** Who is writing, by user id: what they suggest is theirs. */
  by: number;
  /** Whether they may suggest: Suggesting lives in the live document. */
  canSuggest: boolean;
  /** The mode the page has it in, once it can be edited. */
  mode: SuggestionMode;
  /** Hears each switch made in the toolbar, for the page to keep. */
  onModeChange: (mode: SuggestionMode) => void;
}

/** Keeps the editor's suggestion state in step with the page: a reader sees
 *  the document as it stands, a writer has it in the page's mode, and
 *  Suggesting closes where it cannot be. */
export function SuggestionsPlugin({
  by,
  canSuggest,
  mode,
  readOnly,
}: Omit<EditorSuggestions, "onModeChange"> & { readOnly: boolean }) {
  const { output } = useExtensionDependency(SuggestionsExtension);
  useEffect(() => {
    output.by.value = by;
    output.canSuggest.value = canSuggest && !readOnly;
    if (readOnly) output.mode.value = "viewing";
    else output.mode.value = mode === "suggesting" && !canSuggest ? "editing" : mode;
  }, [output, by, canSuggest, mode, readOnly]);
  return null;
}

const MODES = Object.keys(MODE_ICONS) as SuggestionMode[];

/** The toolbar's switch between Editing, Suggesting and Viewing, with
 *  accepting or rejecting every suggestion at once. It names the mode but on a
 *  phone, where its icon shows it. */
export function SuggestionModeMenu({ onChange }: { onChange: (mode: SuggestionMode) => void }) {
  const { t } = useTranslation("editor");
  const { mode, setMode, canSuggest, canSettle, list, acceptAll, rejectAll } = useSuggestions();
  const Current = MODE_ICONS[mode];
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant={modeVariant(mode)}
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
          onValueChange={(value) => {
            setMode(value as SuggestionMode);
            onChange(value as SuggestionMode);
          }}
        >
          {MODES.map((entry) => {
            const Icon = MODE_ICONS[entry];
            return (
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
            );
          })}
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
    <Toggle size="sm" pressed={shown} onPressedChange={setShown}>
      <PencilLineIcon />
      {t("suggestions.show")}
    </Toggle>
  );
}

/** {@link ShowSuggestionsToggle} as an entry of the View menu. */
export function ShowSuggestionsItem() {
  const { t } = useTranslation("editor");
  const [shown, setShown] = useShown();
  return (
    <DropdownMenuCheckboxItem checked={shown} onCheckedChange={setShown}>
      <PencilLineIcon className="size-4" />
      {t("suggestions.margin")}
    </DropdownMenuCheckboxItem>
  );
}

/** Whether the margin shows the comments on words that are resolved: an
 *  entry of the View menu, while there are any. */
export function ShowResolvedItem() {
  const { t } = useTranslation("editor");
  const { output } = useExtensionDependency(SuggestionsExtension);
  const comments = useSignalValue(output.wordComments);
  const shown = useSignalValue(output.resolvedShown);
  if (![...comments.values()].some((comment) => comment.resolved)) return null;
  return (
    <DropdownMenuCheckboxItem
      checked={shown}
      onCheckedChange={(next) => {
        output.resolvedShown.value = next;
      }}
    >
      <MessageSquareCheckIcon className="size-4" />
      {t("wordComments.showResolved")}
    </DropdownMenuCheckboxItem>
  );
}

/** Its children only while the document holds suggestions, or, `none`, only
 *  while it holds none. */
export function IfSuggestions({ none = false, children }: { none?: boolean; children: ReactNode }) {
  const { list } = useSuggestions();
  return list.length > 0 !== none ? children : null;
}
