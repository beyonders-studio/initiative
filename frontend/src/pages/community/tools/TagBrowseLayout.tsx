import { Check, ChevronRight } from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import type { TagSummary } from "@/api/generated/initiativeAPI.schemas";
import { TagTreeView, UNTAGGED_PATH } from "@/components/tags/TagTreeView";
import { getItem, removeItem, setItem } from "@/lib/storage";
import { tagRows } from "@/lib/tags";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/ui/collapsible";
import { colorCss, colorInk } from "@/ui/lib/colors";
import { cn } from "@/ui/lib/utils";

interface TagBrowseLayoutProps {
  /** Whether the tags are shown; the folders can be on their own. */
  showTags?: boolean;
  /** The list's folders, above its tags: the tree, what its heading holds,
   *  and what a phone shows in its place. */
  folders?: { tree: ReactNode; action: ReactNode; trail: ReactNode } | null;
  allTags: TagSummary[];
  tagCounts: Record<number, number>;
  /** How many rows hold each option of a choice tag, by tag. */
  choiceCounts: Record<string, Record<string, number>>;
  /** Offers "Not tagged"; left off where the list cannot be narrowed to it. */
  untaggedCount?: number | null;
  selectedPaths: Set<string>;
  onToggleTag: (fullPath: string, ctrlKey: boolean) => void;
  /** What the picked tags narrow: the tool's own rows, in the picked layout. */
  children: ReactNode;
}

/**
 * A list browsed by tag, by folder or by both: the tag tree beside it on a wide
 * screen, a row of tag chips above it on a phone. Every tool's list is this around its cards or rows
 * when the reader shows its tags.
 */
export const TagBrowseLayout = ({
  showTags = true,
  folders = null,
  allTags,
  tagCounts,
  choiceCounts,
  untaggedCount,
  selectedPaths,
  onToggleTag,
  children,
}: TagBrowseLayoutProps) => {
  const { t } = useTranslation(["tags", "common", "files"]);
  // A chip per tag, or per choice of a choice tag, picked as the tree picks it.
  const chips = tagRows(allTags)
    .map(({ key, tag, option, label }) =>
      option === undefined
        ? { key, path: tag.name, label, color: tag.color, count: tagCounts[tag.id] ?? 0 }
        : { key, path: key, label, color: tag.color, count: choiceCounts[tag.id]?.[option] ?? 0 }
    )
    .filter((chip) => chip.count > 0 || selectedPaths.has(chip.path))
    .sort((a, b) => a.label.localeCompare(b.label));
  const tree = (
    <TagTreeView
      tags={allTags}
      tagCounts={tagCounts}
      choiceCounts={choiceCounts}
      untaggedCount={untaggedCount}
      selectedTagPaths={selectedPaths}
      // Every click adds or drops a tag, as a chip does on a phone.
      onToggleTag={(path) => onToggleTag(path, true)}
    />
  );

  return (
    <div className="flex canvas-sm:flex-row flex-col gap-4">
      {/* On a phone, the tags themselves in a row that scrolls sideways: one
          tap picks or drops a tag, and several can be picked. A tag nothing here carries is
          left out, so the row is only as long as it is useful. */}
      {folders ? <div className="canvas-sm:hidden">{folders.trail}</div> : null}
      <div
        className={cn(
          "-mx-4 canvas-sm:hidden gap-1.5 overflow-x-auto px-4 pb-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden",
          showTags ? "flex" : "hidden"
        )}
      >
        {chips.map((chip) => {
          const selected = selectedPaths.has(chip.path);
          return (
            <button
              key={chip.key}
              type="button"
              aria-pressed={selected}
              onClick={() => onToggleTag(chip.path, true)}
              className={cn(
                "inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 font-medium text-xs transition",
                selected
                  ? "ring-2 ring-foreground ring-offset-1 ring-offset-background"
                  : "opacity-90",
                !chip.color && "bg-muted text-muted-foreground"
              )}
              style={{
                backgroundColor: colorCss(chip.color),
                color: colorInk(chip.color),
              }}
            >
              {selected ? <Check className="h-3 w-3" aria-hidden /> : null}
              {chip.label}
              <span className="tabular-nums opacity-75">{chip.count}</span>
            </button>
          );
        })}
        {untaggedCount != null ? (
          <button
            type="button"
            aria-pressed={selectedPaths.has(UNTAGGED_PATH)}
            onClick={() => onToggleTag(UNTAGGED_PATH, true)}
            className={cn(
              "inline-flex shrink-0 items-center gap-1 rounded-md border border-dashed px-2 py-1 font-medium text-xs transition-colors",
              selectedPaths.has(UNTAGGED_PATH) ? "bg-accent" : "bg-background hover:bg-accent"
            )}
          >
            {t("tree.notTagged")}
            <span className="tabular-nums opacity-70">{untaggedCount}</span>
          </button>
        ) : null}
      </div>
      <div className="canvas-sm:block hidden w-64 shrink-0 rounded-md border border-muted bg-background/40">
        {folders ? (
          <>
            <BrowseSection
              name="folders"
              title={t("common:folders.heading")}
              action={folders.action}
            >
              {folders.tree}
            </BrowseSection>
            {showTags ? (
              <div className="border-muted border-t">
                <BrowseSection name="tags" title={t("common:toolbar.viewTags")}>
                  {tree}
                </BrowseSection>
              </div>
            ) : null}
          </>
        ) : (
          tree
        )}
      </div>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
};

/** One of the two ways to browse, under a heading that folds it away; which
 *  are folded is kept on the device. */
const BrowseSection = ({
  name,
  title,
  action,
  children,
}: {
  name: string;
  title: string;
  action?: ReactNode;
  children: ReactNode;
}) => {
  const key = `files:browse-${name}-folded`;
  const [open, setOpen] = useState(() => getItem(key) !== "true");
  return (
    <Collapsible
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (next) removeItem(key);
        else setItem(key, "true");
      }}
    >
      <div className="flex min-h-10 items-center gap-1 px-2 pt-1">
        <CollapsibleTrigger className="flex min-w-0 flex-1 items-center gap-1 rounded-md py-1 font-medium text-sm">
          <ChevronRight className={cn("h-4 w-4 transition-transform", open && "rotate-90")} />
          {title}
        </CollapsibleTrigger>
        {action}
      </div>
      <CollapsibleContent>{children}</CollapsibleContent>
    </Collapsible>
  );
};
