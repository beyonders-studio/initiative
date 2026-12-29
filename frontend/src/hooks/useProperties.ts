import { useCallback, useMemo } from "react";
import { useTranslation } from "react-i18next";

import { setCollectionFileProperties } from "@/api/generated/files/files";
import type {
  PropertyDefinitionBulkDelete,
  PropertyDefinitionCreate,
  PropertyDefinitionPromote,
  PropertyDefinitionRead,
  PropertyDefinitionUpdate,
  PropertyDefinitionUpdateResponse,
  PropertyOption,
  PropertySummary,
  TagRead,
} from "@/api/generated/initiativeAPI.schemas";
import { ContentKind } from "@/api/generated/initiativeAPI.schemas";
import { setProperties } from "@/api/generated/properties/properties";
import {
  createPropertyDefinition,
  deletePropertyDefinition,
  deletePropertyDefinitions,
  promotePropertyDefinitions,
  updatePropertyDefinition,
  useListPropertyDefinitions,
  useListPropertyDefinitionsByOwner,
  usePreviewPropertyDeletion,
} from "@/api/generated/property-definitions/property-definitions";
import { bulkEditTags, updateTag } from "@/api/generated/tags/tags";
import { itemsOf } from "@/api/items";
import { invalidate, q } from "@/api/query-keys";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useCommunityMutation } from "@/hooks/useApiMutation";
import { type FieldSaveKind, heldKey } from "@/hooks/useFieldSave";
import { useTags } from "@/hooks/useTags";
import { toast } from "@/lib/mascotToast";
import type { MutationOpts } from "@/types/mutation";
import {
  buildUniqueOptionSlug,
  findOptionByLabel,
  ownerColumns,
  type PropertyDefinition,
  type PropertyOwner,
  tagDefinition,
} from "@/ui/properties/propertyHelpers";

// ── Queries ──────────────────────────────────────────────────────────────────

/**
 * List the properties of the tools and collections the reader can open:
 * with ``owner``, that tool's or collection's alone; with ``initiativeId``,
 * those in that initiative.
 */
export const useProperties = (options?: {
  initiativeId?: number;
  owner?: PropertyOwner;
  enabled?: boolean;
}) => {
  const communityId = useActiveCommunityId();
  const initiativeId = options?.initiativeId;
  const params: { initiative_id?: number; owner?: string; owner_id?: number; own?: boolean } = {
    ...ownerColumns(options?.owner),
  };
  if (initiativeId !== undefined) params.initiative_id = initiativeId;
  const hasParams = Object.keys(params).length > 0;
  return useListPropertyDefinitions(communityId, hasParams ? params : undefined, {
    query: { enabled: options?.enabled ?? true, staleTime: 60 * 1000, select: itemsOf },
  });
};

/**
 * The properties of each of an initiative's projects and collections the
 * reader may edit, each under its owner: what the server lists, and only
 * that.
 */
export const usePropertyGroups = (initiativeId: number) => {
  const communityId = useActiveCommunityId();
  const params = { initiative_id: initiativeId };
  return useListPropertyDefinitionsByOwner(communityId, params, {
    query: { staleTime: 60 * 1000 },
  });
};

/** No definitions, as one list, for a read not yet answered. */
export const NO_DEFINITIONS: PropertyDefinitionRead[] = [];

/** The tags that hold a value and reach things in `initiativeId` (every one
 *  the reader sees, without it; the community's, with it null), as the
 *  definitions lists and editors take. */
export const useTagDefinitions = (options: { initiativeId?: number | null; enabled?: boolean }) => {
  const tags = useTags({ initiativeId: options.initiativeId, enabled: options.enabled });
  const data = useMemo(
    () =>
      tags.data?.flatMap((tag) => (tag.type ? [tagDefinition({ ...tag, type: tag.type })] : [])),
    [tags.data]
  );
  return { ...tags, data };
};

/**
 * What can be placed on an item: its owner's properties first (a task's
 * project's, a file's collection's), then the tags that hold a value and
 * reach it. Without an owner, the tags alone; for a tool's own, its own alone,
 * since its tags are in its strip.
 */
export const useOwnedDefinitions = (options: {
  initiativeId?: number;
  owner?: PropertyOwner;
  enabled?: boolean;
}) => {
  const enabled = options.enabled ?? true;
  const owned = options.owner !== undefined;
  const tagged = !options.owner?.own;
  const tags = useTagDefinitions({
    initiativeId: options.initiativeId,
    enabled: enabled && tagged,
  });
  const own = useProperties({
    owner: options.owner,
    enabled: enabled && owned,
  });
  const data = useMemo(
    (): PropertyDefinition[] | undefined =>
      (!tagged || tags.data) && (!owned || own.data)
        ? [...(owned ? (own.data ?? []) : []), ...(tagged ? (tags.data ?? []) : [])]
        : undefined,
    [tags.data, own.data, owned, tagged]
  );
  const isLoading = tags.isLoading || (owned && own.isLoading);
  const isError = tags.isError || (owned && own.isError);
  const isPlaceholderData = tags.isPlaceholderData || (owned && own.isPlaceholderData);
  const { refetch: refetchTags } = tags;
  const { refetch: refetchOwn } = own;
  // The same answer from one render to the next while nothing in it changes.
  return useMemo(
    () => ({
      data,
      isLoading,
      isError,
      /** Whether `data` is a previous place's, shown while this one's is read. */
      isPlaceholderData,
      refetch: () => Promise.all([tagged && refetchTags(), refetchOwn()]),
    }),
    [data, isLoading, isError, isPlaceholderData, refetchTags, refetchOwn, tagged]
  );
};

// ── Mutations ────────────────────────────────────────────────────────────────

export const useCreateProperty = (
  options?: MutationOpts<PropertyDefinitionRead, PropertyDefinitionCreate>
) =>
  useCommunityMutation<PropertyDefinitionRead, PropertyDefinitionCreate>(
    {
      mutationFn: (communityId, data) => createPropertyDefinition(communityId, data),
      // A collection's properties are listed with the collection, and its lists.
      invalidate: (created) =>
        invalidate(
          q.allProperties(),
          ...(created.owner === "collection" ? [q.allCollections()] : [])
        ),
      errorKey: "properties:manager.createError",
    },
    options
  );

export const useUpdateProperty = (
  options?: MutationOpts<
    PropertyDefinitionUpdateResponse,
    { propertyId: number; data: PropertyDefinitionUpdate }
  >
) =>
  useCommunityMutation<
    PropertyDefinitionUpdateResponse,
    { propertyId: number; data: PropertyDefinitionUpdate }
  >(
    {
      mutationFn: (communityId, { propertyId, data }) =>
        updatePropertyDefinition(communityId, propertyId, data),
      // Every row's embedded summaries carry the definition's name, options
      // and color, as a collection's files carry its properties'.
      invalidate: () => invalidate(q.allProperties(), q.allPropertyHolders(), q.allCollections()),
      errorKey: "properties:manager.updateError",
    },
    options
  );

/** What deleting or merging fields changes besides their own: the values
 *  that held them, and the saved filters on them (a list's presets and the
 *  reader's own views of the community's lists). */
const afterFieldsGo = () =>
  invalidate(
    q.allProperties(),
    q.allPropertyHolders(),
    q.allCollections(),
    q.layouts(),
    q.communityViews()
  );

/**
 * How many saved views filter on these definitions of the initiative, whose
 * filters on them deleting them takes out: asked while the delete waits to be
 * confirmed. The server counts everybody's views of the community's lists and
 * names none of them.
 */
export const useDeletePreview = (
  initiativeId: number | null | undefined,
  ids: readonly number[]
) => {
  const communityId = useActiveCommunityId();
  return usePreviewPropertyDeletion(
    communityId,
    { initiative_id: initiativeId ?? 0, ids: [...ids] },
    { query: { enabled: initiativeId != null && ids.length > 0, staleTime: 0, retry: false } }
  );
};

export const useDeleteProperty = (options?: MutationOpts<void, number>) =>
  useCommunityMutation<void, number>(
    {
      mutationFn: (communityId, propertyId) => deletePropertyDefinition(communityId, propertyId),
      invalidate: afterFieldsGo,
      errorKey: "properties:manager.deleteError",
    },
    options
  );

/** Delete several definitions of one initiative at once, or none. */
export const useDeleteProperties = (options?: MutationOpts<void, PropertyDefinitionBulkDelete>) =>
  useCommunityMutation<void, PropertyDefinitionBulkDelete>(
    {
      mutationFn: (communityId, data) => deletePropertyDefinitions(communityId, data),
      invalidate: afterFieldsGo,
      errorKey: "properties:manager.bulkDeleteError",
    },
    options
  );

/** Make properties of one type one of the initiative's tags. Their values,
 *  the layouts that show them and the saved filters on them move with them. */
export const usePromoteProperties = (options?: MutationOpts<TagRead, PropertyDefinitionPromote>) =>
  useCommunityMutation<TagRead, PropertyDefinitionPromote>(
    {
      mutationFn: (communityId, data) => promotePropertyDefinitions(communityId, data),
      invalidate: () => Promise.all([afterFieldsGo(), invalidate(q.allTags())]),
      errorKey: "properties:manager.promoteError",
    },
    options
  );

/**
 * Append a single option to a select / multi_select definition and return
 * the newly-added option. If a case-insensitive label match already exists
 * the existing option is returned without hitting the network, so the UI
 * can use it transparently as "picked" after the user typed an existing
 * label. A failure is toasted here, and rejects.
 */
export const useAppendPropertyOption = () => {
  const { t } = useTranslation("properties");
  const { mutateAsync } = useCommunityMutation({
    mutationFn: async (
      communityId: number,
      vars: { definition: { id: number; options: PropertyOption[]; tag?: boolean }; label: string }
    ) => {
      const label = vars.label.trim();
      if (!label) {
        throw new Error("Option label cannot be empty");
      }
      const existing = findOptionByLabel(vars.definition, label);
      if (existing) {
        return { option: existing, created: false as const };
      }
      const currentOptions = vars.definition.options;
      const slug = buildUniqueOptionSlug(label, currentOptions);
      const nextOptions: PropertyOption[] = [
        ...currentOptions,
        { value: slug, label, color: null },
      ];
      // Options alone sent is the change any member may make of a tag.
      const options = vars.definition.tag
        ? ((await updateTag(communityId, vars.definition.id, { options: nextOptions })).options ??
          [])
        : (
            await updatePropertyDefinition(communityId, vars.definition.id, {
              options: nextOptions,
            })
          ).definition.options;
      // The server keeps options it already holds as they are, so the one
      // asked for is only there if it came back under this label.
      const stored = findOptionByLabel({ options }, label);
      if (!stored) {
        void invalidate(q.allProperties(), q.allTags());
        throw new Error("Option was not added");
      }
      return { option: stored, created: true as const };
    },
    invalidate: (result) => {
      void invalidate(q.allProperties(), q.allPropertyHolders(), q.allTags());
      if (result.created) {
        toast.success(t("input.optionAdded"));
      }
    },
    errorKey: "properties:input.optionAddFailed",
  });

  return useCallback(
    (definition: { id: number; options: PropertyOption[]; tag?: boolean }, label: string) =>
      mutateAsync({ definition, label }).then(({ option }) => option),
    [mutateAsync]
  );
};

/** Anything that carries property values. */
type PropertyHolder = { properties: PropertySummary[] };

/**
 * How each kind of row's properties are saved, one value at a time, where the
 * page holds no read of the row to write answers into: they are held where
 * {@link useHeldItem} reads them.
 */
export const propertySaves = Object.fromEntries(
  Object.values(ContentKind).map((target): [ContentKind, FieldSaveKind<PropertyHolder, never>] => [
    target,
    {
      name: `properties-${target}`,
      readKey: (communityId, id) => heldKey(`properties-${target}`, communityId, id),
      // Only its properties are saved this way.
      patch: () => Promise.reject(new Error("a row's properties take no patch")),
      properties: target,
      lists: () => q.propertyHolder(target),
      itself: () => ({}),
    },
  ])
) as Record<ContentKind, FieldSaveKind<PropertyHolder, never>>;

/** A counter on an item a list shows, stepped up or down: a property's, or
 *  a tag's, as `tagAsProperty` reads it. */
export type CounterStep = {
  itemId: number;
  summary: PropertySummary & { tag?: boolean };
  up: boolean;
};

/**
 * Steps counters on the `target`s a list shows, each from what it holds when
 * the step lands, and has the reads showing it read it again. A collection's
 * properties are the collection's, so it is stepped through the collection.
 * Answers the item's values as the server then holds them; a tag's step
 * answers none, and shows until the list is read again.
 */
export const useStepCounter = (target: ContentKind) =>
  useCommunityMutation<PropertySummary[], CounterStep>({
    mutationFn: (communityId, { itemId, summary, up }) => {
      if (summary.tag) {
        return bulkEditTags(communityId, {
          target_type: target,
          target_ids: [itemId],
          steps: [{ tag_id: summary.property_id, up }],
        }).then(() => []);
      }
      const body = { merge: true, steps: [{ property_id: summary.property_id, up }] };
      const set =
        summary.owner === "collection" && summary.owner_id !== null
          ? setCollectionFileProperties(communityId, summary.owner_id, itemId, body)
          : setProperties(communityId, target, itemId, body);
      return set.then(itemsOf);
    },
    invalidate: () =>
      invalidate(
        q.propertyHolder(target),
        ...(target === ContentKind.file ? [q.allCollections()] : [])
      ),
    errorKey: "properties:manager.setValuesError",
  });
