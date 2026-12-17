import type { LexicalEditor } from "lexical";
import { $insertNodes } from "lexical";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type { SearchSuggestion, SmartChipKind } from "@/api/generated/initiativeAPI.schemas";
import { $createSmartChipNode } from "@/components/editor/nodes/smart-chip-node";
import { useReferenceKinds } from "@/hooks/useReferenceKinds";
import { useCommunityPickerSuggestions } from "@/hooks/useSearch";
import { chipEntityType } from "@/lib/smartChips";
import { Command, CommandGroup, CommandInput, CommandItem, CommandList } from "@/ui/command";
import { useDebouncedValue } from "@/ui/lib/useDebouncedValue";
import { cn } from "@/ui/lib/utils";

/** How many things the chip picker offers. */
const LIMIT = 8;

interface SmartChipInsertDialogProps {
  /** The fact to show: the `/` menu and the Insert menu have an entry per
   *  fact. */
  chipKind?: SmartChipKind;
  /** Choosing a thing to show in full rather than a chip: the choice is
   *  handed here, for the embed's settings to go on from. Anything a `#` link
   *  can name can be embedded. */
  onPickEmbed?: (suggestion: SearchSuggestion) => void;
  initiativeId: number | null;
  activeEditor: LexicalEditor;
  onClose: () => void;
}

/**
 * Choosing what a chip is about.
 *
 * The same lookup every picker in the app goes through, narrowed to what a chip
 * can be about. The fact was chosen on the way in, so this asks only which
 * thing, as it does for an embed.
 */
export function SmartChipInsertDialog({
  chipKind,
  onPickEmbed,
  initiativeId,
  activeEditor,
  onClose,
}: SmartChipInsertDialogProps) {
  const { t } = useTranslation("editor");
  const referenceKinds = useReferenceKinds();
  const searchRef = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const debounced = useDebouncedValue(query, 200);

  // `autoFocus` alone loses this race. Whatever opened the dialog hands focus
  // back as it goes — the toolbar's select restores its trigger, the `/` menu
  // returns to the editor — and that happens after the dialog has mounted, so
  // the caret lands anywhere but here. Taking it on the next frame is after
  // both, which is the whole trick.
  useEffect(() => {
    const frame = requestAnimationFrame(() => searchRef.current?.focus());
    return () => cancelAnimationFrame(frame);
  }, []);

  const types: string[] = chipKind ? [chipEntityType(chipKind)] : referenceKinds.mentionable;
  // A chip points at work inside this document's own initiative, so a document
  // that belongs to none has nothing to offer and should say so.
  const hasInitiative = (initiativeId ?? 0) > 0;

  const {
    items: shown,
    searched,
    stale,
    isFetching,
  } = useCommunityPickerSuggestions(debounced, {
    types,
    initiative_id: initiativeId ?? undefined,
    is_template: false,
    limit: LIMIT,
    enabled: hasInitiative,
  });

  const choose = (suggestion: SearchSuggestion) => {
    if (!chipKind) return onPickEmbed?.(suggestion);
    activeEditor.update(() => {
      // The title is stored as the fallback: what an export shows, and what
      // stands in if the thing is later out of reach.
      $insertNodes([$createSmartChipNode(chipKind, suggestion.entity_id, suggestion.title)]);
    });
    onClose();
  };

  const emptyMessage = !hasInitiative
    ? t("smartChips.noInitiative")
    : isFetching
      ? t("smartChips.searching")
      : searched
        ? t("smartChips.noMatches", { query: debounced })
        : t("smartChips.nothingYet");
  // The initiative is only worth explaining where there is one; a document
  // outside every initiative has already been told the whole story.
  const showScopeHint = hasInitiative && searched && !isFetching;

  return (
    <div className="space-y-2">
      {/* The field lives INSIDE the Command, which is what makes the list
          navigable: cmdk moves the highlight and answers Enter only for the
          input it owns. A search box beside a Command looks identical and
          leaves every suggestion mouse-only. */}
      <Command shouldFilter={false} className="border">
        <CommandInput
          ref={searchRef}
          value={query}
          onValueChange={setQuery}
          placeholder={t("smartChips.searchPlaceholder")}
          aria-label={t("smartChips.searchPlaceholder")}
        />
        <CommandList>
          {shown.length ? (
            <CommandGroup heading={searched ? undefined : t("smartChips.recent")}>
              {shown.map((suggestion) => {
                const Icon = referenceKinds.icon(suggestion.entity_type);
                return (
                  <CommandItem
                    key={`${suggestion.entity_type}:${suggestion.entity_id}`}
                    value={`${suggestion.entity_type}:${suggestion.entity_id}`}
                    onSelect={() => !stale && choose(suggestion)}
                    disabled={stale}
                    className={cn("flex items-center gap-2", stale && "opacity-50")}
                  >
                    <Icon className="h-4 w-4 shrink-0" />
                    <span className="truncate">{suggestion.title}</span>
                    {types.length > 1 && (
                      <span className="ml-auto shrink-0 text-muted-foreground text-xs">
                        {referenceKinds.label(suggestion.entity_type)}
                      </span>
                    )}
                  </CommandItem>
                );
              })}
            </CommandGroup>
          ) : (
            // Every one of these used to render as an empty box, which reads as
            // a broken dialog rather than as an answer.
            <div className="space-y-1 px-3 py-6 text-center">
              <p className="text-muted-foreground text-sm">{emptyMessage}</p>
              {showScopeHint && (
                <p className="text-muted-foreground/80 text-xs">{t("smartChips.scopeHint")}</p>
              )}
            </div>
          )}
        </CommandList>
      </Command>
    </div>
  );
}
