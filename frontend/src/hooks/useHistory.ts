/**
 * Reading an item's history, naming a version and putting one back.
 *
 * A restore is an edit: what the item held at the version goes back through
 * the writes its own page makes, one save per part (its fields, the people on
 * it, its properties, its tags, its body), so every check an edit passes, a
 * restore passes, and a part that is refused is said by name.
 */

import { useInfiniteQuery, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef } from "react";
import { useTranslation } from "react-i18next";

import {
  getReadCellHistoryQueryKey,
  getReadHistoryQueryKey,
  getReadVersionBodyQueryKey,
  readCellHistory,
  readHistory,
  readVersionBody,
  useNameVersion as useNameVersionMutation,
} from "@/api/generated/history/history";
import {
  ContentKind,
  PropertyType,
  type TagSummary,
  type Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { type Held, isTag, PEOPLE_ON, setAt } from "@/components/tools/history/versions";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { type FieldSaveKind, useItemFieldSave } from "@/hooks/useFieldSave";
import { propertySaves } from "@/hooks/useProperties";
import { useTags } from "@/hooks/useTags";
import { useSetToolTags } from "@/hooks/useToolTags";
import { getErrorMessage } from "@/lib/errorMessage";
import { toast } from "@/lib/mascotToast";
import { tagsIn } from "@/lib/tags";
import { isBuiltInTool } from "@/lib/tools";
import { listFormat } from "@/ui/lib/intl";
import { signatureValue } from "@/ui/properties/propertyHelpers";

/** How many revisions a page of history holds. */
const PAGE_SIZE = 100;

/** The item a history is of, as its page holds it: its read, which says
 *  what it holds now of what a restore puts back as a set (its tags, the
 *  people on it) and what its values are read against (its project). */
export type HistoryItem = { id: number };

/** What the item's read holds under `field`, whatever its kind. */
export const itemField = (item: HistoryItem, field: string): unknown =>
  (item as Readonly<Record<string, unknown>>)[field];

/** The item's own update, as its page sends it: answers once saved, and
 *  rejects with why where it is refused. */
export type SaveFields = (patch: Record<string, unknown>) => Promise<unknown>;

/**
 * The item's own update through its kind's field save (a task's, an event's,
 * a notice's, a plug-in row's), for a restore: rejects with why where it is
 * refused. `toPatch` turns its columns into its update where that does not
 * take them by their names.
 */
export const useFieldRestore = <I, P>(
  saves: FieldSaveKind<I, P>,
  id: number,
  toPatch?: (columns: Record<string, unknown>) => P
): SaveFields => {
  const { t } = useTranslation("history");
  const refused = useRef<unknown>(null);
  const fields = useItemFieldSave(saves, id, t("restore.parts.fields"), {
    onFailed: (error) => {
      refused.current = error;
    },
  });
  return async (columns) => {
    refused.current = null;
    // An update takes the item's own columns by their names, unless its kind
    // says how it takes them.
    const patch = toPatch ? toPatch(columns) : (columns as P);
    if (!(await fields.save({ patch, shows: {} }))) throw refused.current;
  };
};

/** Every revision of the item read so far, newest first, a page at a time:
 *  read afresh each time the sheet opens, and only while `enabled`. */
export const useItemHistory = (kind: string, itemId: number, enabled = true) => {
  const communityId = useActiveCommunityId();
  return useInfiniteQuery({
    enabled,
    // Under the history's own address, so a write that names it reaches it.
    queryKey: [...getReadHistoryQueryKey(communityId, kind, itemId), "pages"],
    queryFn: ({ pageParam, signal }) =>
      readHistory(
        communityId,
        kind,
        itemId,
        { cursor: pageParam, limit: PAGE_SIZE },
        undefined,
        signal
      ),
    initialPageParam: null as number | null,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    staleTime: 0,
  });
};

/** The body at one of the item's body saves, which never changes once
 *  kept; nothing is read for no save (`null`). */
export const useVersionBody = (kind: string, itemId: number, revisionId: number | null) => {
  const communityId = useActiveCommunityId();
  return useQuery({
    queryKey: getReadVersionBodyQueryKey(communityId, kind, itemId, revisionId ?? 0),
    queryFn: ({ signal }) =>
      readVersionBody(communityId, kind, itemId, revisionId ?? 0, undefined, signal),
    enabled: revisionId !== null,
    staleTime: Number.POSITIVE_INFINITY,
    select: (body) => body.content,
  });
};

/** The body at each of several of the item's body saves, in their order:
 *  undefined for each still being read; `failed` where one could not be. */
export const useVersionBodies = (kind: string, itemId: number, revisionIds: readonly number[]) => {
  const communityId = useActiveCommunityId();
  return useQueries({
    queries: revisionIds.map((revisionId) => ({
      queryKey: getReadVersionBodyQueryKey(communityId, kind, itemId, revisionId),
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        readVersionBody(communityId, kind, itemId, revisionId, undefined, signal),
      staleTime: Number.POSITIVE_INFINITY,
    })),
    combine: (results) => ({
      contents: results.map((result) => result.data?.content),
      pending: results.some((result) => result.isPending),
      failed: results.some((result) => result.isError),
      retry: () => {
        for (const result of results) if (result.isError) void result.refetch();
      },
    }),
  });
};

/** Reads the body at one of the item's body saves, from the cache where it
 *  was read already: for a restore or a copy, which need it now. */
export const useReadVersionBody = (kind: string, itemId: number) => {
  const communityId = useActiveCommunityId();
  const queryClient = useQueryClient();
  return (revisionId: number) =>
    queryClient
      .fetchQuery({
        queryKey: getReadVersionBodyQueryKey(communityId, kind, itemId, revisionId),
        queryFn: () => readVersionBody(communityId, kind, itemId, revisionId),
        staleTime: Number.POSITIVE_INFINITY,
      })
      .then((body) => body.content);
};

/** Each change to one cell of a spreadsheet, newest first: read while
 *  `cell` names one. */
export const useCellHistory = (
  kind: string,
  itemId: number,
  cell: { sheet: string; cell: string } | null
) => {
  const communityId = useActiveCommunityId();
  return useQuery({
    queryKey: getReadCellHistoryQueryKey(communityId, kind, itemId, cell ?? undefined),
    queryFn: ({ signal }) =>
      readCellHistory(
        communityId,
        kind,
        itemId,
        cell ?? { sheet: "", cell: "" },
        undefined,
        signal
      ),
    enabled: cell !== null,
    staleTime: 0,
  });
};

/** A body a restore cannot put back: the version is older than any save of
 *  it that was kept. */
export class UnkeptBodyError extends Error {}

/** Refreshes the item's history wherever it is shown. */
export const useRefreshHistory = (kind: string, itemId: number) => {
  const communityId = useActiveCommunityId();
  const queryClient = useQueryClient();
  return () =>
    queryClient.invalidateQueries({
      queryKey: getReadHistoryQueryKey(communityId, kind, itemId),
    });
};

/** Names a version on its newest revision, or takes its name off with an
 *  empty one. */
export const useNameVersion = (kind: string, itemId: number) => {
  const { t } = useTranslation("history");
  const communityId = useActiveCommunityId();
  const refresh = useRefreshHistory(kind, itemId);
  const mutation = useNameVersionMutation({
    mutation: {
      onSuccess: (named) => {
        toast.success(t(named.name ? "name.saved" : "name.cleared"));
        return refresh();
      },
      onError: (error) => toast.error(getErrorMessage(error, "history:name.error")),
    },
  });
  return {
    pending: mutation.isPending,
    name: (revisionId: number, name: string) =>
      mutation.mutateAsync({
        communityId,
        kind,
        itemId,
        revisionId,
        data: { name: name.trim() || null },
      }),
  };
};

/** The parts a restore saves one at a time, in this order. */
type Part = "fields" | "people" | "properties" | "tags" | "body";

/** The ids of what `item` holds under `field` (its tags, its people), or
 *  null where its read does not say, which nothing is then put back over. */
const idsOf = (item: HistoryItem, field: string): number[] | null => {
  const held = itemField(item, field);
  return Array.isArray(held)
    ? held.flatMap((each) =>
        typeof each === "object" && each !== null && typeof each.id === "number" ? [each.id] : []
      )
    : null;
};

const isContentKind = (kind: string): kind is ContentKind => Object.hasOwn(ContentKind, kind);

/**
 * Puts the item back as it was at a version: its own fields through `save`,
 * the people on it through the same, its property values through the
 * properties route and its tags through the tags route, or through `save`
 * for an item whose update sets them, and last, where given, its `body`.
 * `shown` says which of its fields the history shows, which are the ones
 * that go back.
 */
export const useVersionRestore = ({
  kind,
  item,
  save,
  shown,
}: {
  kind: string;
  item: HistoryItem;
  save: SaveFields;
  shown: (column: string) => boolean;
}) => {
  const { t, i18n } = useTranslation("history");
  const refresh = useRefreshHistory(kind, item.id);
  const refused = useRef<unknown>(null);
  // Only a kind of content holds properties; another's are never sent.
  const properties = useItemFieldSave(
    propertySaves[isContentKind(kind) ? kind : ContentKind.task],
    item.id,
    t("restore.parts.properties"),
    { onFailed: (error) => (refused.current = error) }
  );
  const setTags = useSetToolTags(kind as Tool);
  // What kind each tag is, for one taken off since, which the item no
  // longer says.
  const known = useTags().data;

  return async (held: Held, body?: () => Promise<unknown>): Promise<void> => {
    const parts: [Part, () => Promise<unknown>][] = [];
    const fields = Object.fromEntries(
      Object.entries(held.fields).filter(([column]) => shown(column))
    );
    if (Object.keys(fields).length) parts.push(["fields", () => save(fields)]);
    for (const [source, { read, patch }] of Object.entries(PEOPLE_ON)) {
      const current = idsOf(item, read);
      const ids = current && setAt(current, held.filed, (end) => end.source === source);
      if (ids) parts.push(["people", () => save({ [patch]: ids })]);
    }
    if (held.properties.size && isContentKind(kind)) {
      // A signature is its signer's alone: writing it back would sign it.
      const values = [...held.properties].filter(
        ([, value]) => value !== null && !signatureValue(value)
      );
      const removed = [...held.properties].flatMap(([id, value]) => (value === null ? [id] : []));
      parts.push([
        "properties",
        async () => {
          refused.current = null;
          const saved = await properties.save({
            properties: {
              values: values.map(([property_id, value]) => ({ property_id, value })),
              removed,
            },
            shows: {},
          });
          if (!saved) throw refused.current;
        },
      ]);
    }
    const tags = idsOf(item, "tags");
    const current = itemField(item, "tags");
    const carried = new Map(
      (Array.isArray(current) ? (current as TagSummary[]) : []).map((tag) => [tag.id, tag])
    );
    // A value goes back on a tag of a known kind but a signature, which is
    // its signer's alone.
    const valued = (id: number) => {
      const type = carried.get(id)?.type ?? known?.find((tag) => tag.id === id)?.type;
      return Boolean(type) && type !== PropertyType.signature;
    };
    // A tag on it then and now whose value moved since takes that value
    // back, emptied included.
    const cameOrWent = new Set(held.filed.filter(isTag).map((end) => end.id));
    const revalued = new Map(
      [...held.tags].filter(([id]) => carried.has(id) && !cameOrWent.has(id) && valued(id))
    );
    const tagIds = tags && (setAt(tags, held.filed, isTag) ?? (revalued.size ? tags : null));
    if (tagIds) {
      // A tag it still carries keeps its value, or takes back the one it
      // held; one put back holds the value it had.
      const given = [
        ...tagsIn(tagIds.flatMap((id) => (revalued.has(id) ? [] : (carried.get(id) ?? [])))),
        ...[...revalued].map(([tag_id, value]) => ({ tag_id, value })),
        ...tagIds
          .filter((id) => !carried.has(id))
          .map((id) => {
            const value = held.tags.get(id);
            return value != null && valued(id) ? { tag_id: id, value } : { tag_id: id };
          }),
      ];
      // A tool's tags are set on the tags route; anything inside one sets
      // them with its own update.
      parts.push([
        "tags",
        () =>
          isBuiltInTool(kind)
            ? setTags.mutateAsync({ id: item.id, tags: given })
            : save({ tags: given }),
      ]);
    }

    // Last: the body's own save, which merges into an open room as an edit.
    if (body) parts.push(["body", body]);

    if (!parts.length) {
      toast.info(t("restore.nothing"));
      return;
    }
    const failed: { part: Part; error: unknown }[] = [];
    for (const [part, run] of parts) {
      try {
        await run();
      } catch (error) {
        failed.push({ part, error });
      }
    }
    void refresh();
    if (!failed.length) {
      toast.success(t("restore.done"));
      return;
    }
    const named = [...new Set(failed.map(({ part }) => t(`restore.parts.${part}`)))];
    toast.error(
      t(failed.length === parts.length ? "restore.failed" : "restore.partly", {
        parts: listFormat(i18n.language, { type: "conjunction" }).format(named),
      }),
      {
        description:
          failed[0].error instanceof UnkeptBodyError
            ? t("body.unkept")
            : getErrorMessage(failed[0].error, "history:restore.refused"),
      }
    );
  };
};
