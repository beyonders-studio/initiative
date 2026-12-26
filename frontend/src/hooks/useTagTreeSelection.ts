import { useEffect, useMemo, useState } from "react";

import type { FilterCondition } from "@/api/generated/initiativeAPI.schemas";
import { UNTAGGED_PATH } from "@/components/tags/TagTreeView";
import { useTags } from "@/hooks/useTags";
import { onThing, tagRows } from "@/lib/tags";

/**
 * What a tag tree has picked out, for a list browsed by tag.
 *
 * A click picks one tag, or drops it if it was the only one; Ctrl/Cmd+click
 * adds or removes one. A picked tag stands for itself and everything under it,
 * so `tagIds` is what the list's `tag_ids` filter takes. A picked choice of a
 * choice tag ("Approval: Draft", picked by its row's key) is one of
 * `choiceConditions`, the things whose value holds it. The pick is cleared
 * whenever the tags view is left. With `initiativeId`, the tags are the
 * community's and that initiative's.
 */
export const useTagTreeSelection = (active: boolean, initiativeId?: number | null) => {
  const { data: tags } = useTags({ initiativeId });
  const allTags = useMemo(() => (tags ?? []).map((tag) => onThing(tag)), [tags]);
  const [selectedPaths, setSelectedPaths] = useState<Set<string>>(new Set());

  useEffect(() => {
    if (!active) setSelectedPaths(new Set());
  }, [active]);

  const toggle = (fullPath: string, ctrlKey: boolean) => {
    setSelectedPaths((prev) => {
      const next = new Set(prev);
      if (ctrlKey) {
        if (next.has(fullPath)) next.delete(fullPath);
        else next.add(fullPath);
      } else if (next.size === 1 && next.has(fullPath)) {
        next.clear();
      } else {
        next.clear();
        next.add(fullPath);
      }
      return next;
    });
  };

  const { tagIds, choiceConditions } = useMemo(() => {
    if (!active || selectedPaths.size === 0) return { tagIds: [], choiceConditions: [] };
    const paths = [...selectedPaths];
    return {
      // Every tag of that name or under it, the community's and an
      // initiative's alike.
      tagIds: allTags
        .filter((tag) => paths.some((path) => tag.name === path || tag.name.startsWith(`${path}/`)))
        .map((tag) => tag.id),
      choiceConditions: tagRows(allTags)
        .filter((row) => row.option !== undefined && selectedPaths.has(row.key))
        .map(
          (row): FilterCondition => ({
            field: "tag_values",
            op: "eq",
            value: { tag_id: row.tag.id, value: row.option },
          })
        ),
    };
  }, [active, selectedPaths, allTags]);

  return {
    allTags,
    selectedPaths,
    toggle,
    tagIds,
    choiceConditions,
    wantsUntagged: active && selectedPaths.has(UNTAGGED_PATH),
  };
};
