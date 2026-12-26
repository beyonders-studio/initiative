import {
  ContentKind,
  type TagSummary,
  type TagValueInput,
} from "@/api/generated/initiativeAPI.schemas";
import { setTags } from "@/api/generated/tags/tags";
import { itemsOf } from "@/api/items";
import { invalidate, q } from "@/api/query-keys";
import { useCommunityMutation } from "@/hooks/useApiMutation";
import { type FieldSaveKind, heldKey } from "@/hooks/useFieldSave";
import type { MutationOpts } from "@/types/mutation";

/**
 * The one set-tags mutation for every tool: PUTs the WHOLE list of tags, each
 * with its value (the picker owns the complete selection, so there is no
 * read-modify), to `/tags/values/{tool}/{id}`, then invalidates that tool's
 * list + detail queries so every consumer reflects the change.
 *
 * Tasks and events are sub-resources, not tools: their tags are set by their
 * own update (`tags` on the PATCH).
 */
export const useSetToolTags = (
  tool: string,
  options?: MutationOpts<TagSummary[], { id: number; tags: TagValueInput[] }>
) =>
  useCommunityMutation<TagSummary[], { id: number; tags: TagValueInput[] }>(
    {
      mutationFn: (communityId, { id, tags }) =>
        setTags(communityId, tool, id, { tags }).then(itemsOf),
      invalidate: (_data, vars) => invalidate(q.tool(tool, vars.id)),
      errorKey: "tags:toolTagsError",
    },
    options
  );

/** Anything that carries tags, and the change that sets them whole. */
export type TagHolder = { tags?: TagSummary[] };
export type TagsPatch = { tags?: TagValueInput[] | null };

/**
 * How each kind's tags are saved field by field where the page holds no read
 * of the item to write answers into: set whole when picked, or one tag's value
 * at a time. Answers are held where {@link useHeldItem} reads them, apart from
 * its properties' (`propertySaves`), so each holds its own copy.
 */
export const tagSaves = Object.fromEntries(
  Object.values(ContentKind).map((target): [ContentKind, FieldSaveKind<TagHolder, TagsPatch>] => [
    target,
    {
      name: `tags-${target}`,
      readKey: (communityId, id) => heldKey(`tags-${target}`, communityId, id),
      patch: (communityId, id, { tags }) =>
        setTags(communityId, target, id, { tags: tags ?? [] }).then((answer) => ({
          tags: itemsOf(answer),
        })),
      tags: target,
      lists: () => q.propertyHolder(target),
      itself: () => ({}),
    },
  ])
) as Record<ContentKind, FieldSaveKind<TagHolder, TagsPatch>>;
