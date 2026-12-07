import { keepPreviousData, useQuery } from "@tanstack/react-query";

import type {
  ControlPicks,
  DashboardControlsRead,
  DashboardDataResponse,
  DashboardWidgetData,
  LoadWidgetSummaryParams,
  QueryResponse,
} from "@/api/generated/initiativeAPI.schemas";
import { loadWidgetData, loadWidgetSummary, runQuery } from "@/api/generated/query/query";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useDashboardControls, useFilterKeys } from "@/hooks/useDashboardControls";
import { busyRetryDelay, inQueryLane, retryWhileBusy } from "@/lib/queryLane";
import { singularOf } from "@/lib/tools";
import { previewPicks } from "@/lib/widgets/controls";
import type { DashboardControl } from "@/lib/widgets/definition";
import type { QueryOpts } from "@/types/query";

/**
 * Run one statement and cache what it returned.
 *
 * A read that happens to be spelled as a POST — a statement is too long for a
 * query string and would be logged everywhere one goes. So the caching this
 * needs is stated here rather than taken from the generated mutation hook,
 * which has none: two tiles running the same statement share one request, and a
 * canvas of them re-runs on the same terms as every other list on the page.
 *
 * The key carries the statement itself, because the statement *is* the request
 * — and the initiative beside it, because the same statement asked about two
 * initiatives is two different answers, and what its widget sits on.
 */
export const sqlQueryKey = (
  communityId: number,
  sql: string,
  initiativeId?: number,
  subject?: string,
  picks?: ControlPicks
) => ["query", communityId, sql, initiativeId ?? null, subject ?? null, picks ?? null] as const;

/** The widgets saved on one thing (a dashboard, a document, a spreadsheet),
 *  answered together. Keyed by that thing's reference rather than by what its
 *  widgets ask, because the statements and a plug-in widget's parameters are
 *  the server's to look up — the whole point of the endpoint behind it. A
 *  dashboard's control picks end the key, so a change answers anew and picks
 *  seen before answer from the cache, while a change the realtime channel
 *  reports still matches every one by the start of the key. */
export const canvasDataKey = (communityId: number, subject: string, picks?: ControlPicks) =>
  ["query", "canvas", communityId, subject, picked(picks)] as const;

/** Picks that pick something, or null: a dashboard opened with none shares
 *  its answer with a card or a document that has none to give. */
const picked = (picks?: ControlPicks): ControlPicks | null =>
  picks && Object.keys(picks).length ? picks : null;

/** The canvas a dashboard's widgets are answered from, with its controls'
 *  picks: shared by every tile on it and by the controls bar. */
export const useCanvasData = <T>(
  subject: string | null,
  select: (data: DashboardDataResponse) => T,
  options?: { enabled?: boolean }
) => {
  const communityId = useActiveCommunityId();
  const picks = useDashboardControls()?.picks;
  return useQuery<DashboardDataResponse, Error, T>({
    queryKey: canvasDataKey(communityId, subject ?? "", picks),
    queryFn: () => loadWidgetData(communityId, subject as string, picked(picks) ?? undefined),
    select,
    // Not retried, for the same reason: a statement either resolves against the
    // registry or it does not — except for a community with no free slot, which a
    // canvas can still meet while somebody else's is loading.
    retry: retryWhileBusy,
    retryDelay: busyRetryDelay,
    // A canvas re-renders with what it sits on momentarily unknown — while its
    // own read is in flight, or on the way back from one — and a reader's new
    // pick is a new key. Without this the key changes under the tile and it
    // blanks to a fresh entry with nothing in it, so a dashboard that was
    // showing figures shows none for a beat and then shows them again. The
    // last answer stays on screen until the next one is ready.
    placeholderData: keepPreviousData,
    enabled: Boolean(subject) && (options?.enabled ?? true),
  });
};

/** A summary read for a widget not placed yet, by the thing it names and the
 *  part of it shown. */
export const widgetSummaryKey = (
  communityId: number,
  ref: string,
  section: LoadWidgetSummaryParams | null
) => ["query", "summary", communityId, ref, section] as const;

/** The summary of the thing `ref` names, for a summary widget not placed
 *  anywhere yet: the config dialog's preview, and one in a document whose room
 *  has not saved it. A placed one is answered with its canvas. */
export const useWidgetSummary = (
  ref: string | null,
  section: LoadWidgetSummaryParams | null | undefined,
  options?: { enabled?: boolean }
) => {
  const communityId = useActiveCommunityId();
  return useQuery<DashboardWidgetData>({
    queryKey: widgetSummaryKey(communityId, ref ?? "", section ?? null),
    queryFn: ({ signal }) =>
      loadWidgetSummary(communityId, ref as string, section ?? undefined, undefined, signal),
    placeholderData: keepPreviousData,
    enabled: Boolean(ref) && (options?.enabled ?? true),
  });
};

/**
 * `initiativeId` narrows the answer to one initiative.
 *
 * A statement names datasets, not a scope, so a surface that belongs to an
 * initiative has to say which one or it gets every initiative its reader is in.
 * The narrowing is applied by the policies on the tables the statement reads,
 * so it removes rows and never adds any.
 *
 * `subject` is what the widget the statement is written for sits on
 * (`dashboard:7`, `file:12`). A statement that calls a plug-in is read only for
 * somebody who may change it.
 */
const NO_CONTROLS: readonly DashboardControl[] = [];

export const useSqlQuery = (
  sql: string | null,
  initiativeId: number | undefined,
  subject: string | undefined,
  options?: QueryOpts<QueryResponse>
) => {
  const communityId = useActiveCommunityId();
  // On a dashboard, what its controls show, so a preview shows what its tile does.
  const dashboard = useDashboardControls();
  const filterKeys = useFilterKeys(dashboard?.controls ?? NO_CONTROLS);
  const picks = dashboard
    ? previewPicks(dashboard.controls, dashboard.picks, new Set(filterKeys.values()))
    : undefined;
  return useQuery<QueryResponse>({
    queryKey: sqlQueryKey(
      communityId,
      sql ?? "",
      initiativeId,
      subject,
      picked(picks) ?? undefined
    ),
    queryFn: () =>
      inQueryLane(communityId, () =>
        runQuery(communityId, {
          sql: sql ?? "",
          initiative_id: initiativeId,
          subject,
          ...(picked(picks) ? { controls: picks } : {}),
        })
      ),
    // Not retried: a statement either resolves against the registry or it does
    // not, and a refused one is refused the same way every time. A community with
    // no free slot is the one failure that says nothing about the statement,
    // so it — and only it — comes back.
    retry: retryWhileBusy,
    retryDelay: busyRetryDelay,
    ...options,
    enabled: Boolean(sql) && (options?.enabled ?? true),
  });
};

/**
 * What one saved widget reads, as its canvas answered it: a statement's rows in
 * `data`, or a plug-in widget's rows and values in `plugin`.
 *
 * A canvas is every widget saved on one thing — a dashboard, a document, a
 * spreadsheet — read as a whole: one request answers every widget on it that
 * reads data, its statements run by the server as one statement, so the tiles
 * read the same moment and share the work. Each tile selects its own entry from
 * that answer. The request names the thing and nothing else: what runs is
 * each widget's saved statement, and each plug-in widget's endpoint with its
 * saved parameters, looked up server-side. That is what lets a dashboard show
 * rows a reader could not otherwise reach — the question is the one somebody
 * published, and a reader has no way to ask a different one of the same grants.
 */
export const useWidgetQuery = (
  subject: string | null,
  widgetId: string | null,
  options?: { enabled?: boolean }
) => {
  const addressed = Boolean(subject && widgetId);
  const canvas = useCanvasData<{
    entry: DashboardWidgetData | null;
    controls: DashboardControlsRead | null;
  }>(
    addressed ? subject : null,
    (data) => ({ entry: data.widgets[widgetId ?? ""] ?? null, controls: data.controls ?? null }),
    { enabled: addressed && (options?.enabled ?? true) }
  );
  const entry = canvas.data?.entry;
  return {
    data: entry?.result ?? undefined,
    /** The same statement over the Date range's comparison, and the days
     *  that comparison came to. */
    compare: entry?.compare ?? undefined,
    controls: canvas.data?.controls ?? undefined,
    plugin: entry?.plugin ?? undefined,
    summary: entry?.summary ?? undefined,
    /** The thing the widget names that its reader may not open. */
    refused: entry?.refused ?? undefined,
    isLoading: canvas.isLoading,
    /** The canvas answered and has nothing saved for this widget: one placed
     *  in a document or a spreadsheet whose room has not saved it yet. */
    missing: canvas.isSuccess && entry === null,
    // A widget the answer has nothing for has nothing stored to read, and one
    // with an error was refused on its own: both read as this tile's failure,
    // not the canvas's.
    isError: canvas.isError || (canvas.isSuccess && (entry === null || Boolean(entry?.error))),
    refetch: canvas.refetch,
  };
};

/** One change the realtime channel reported, as far as a canvas cares. */
export type CanvasChange = {
  resource?: { type: string; id: number };
  /** What it sits in, innermost first: a response's form, a task's project. */
  parents?: { type: string; id: number }[];
  initiative_id?: number | null;
};

/** The things a change is to or in, as `kind:id`: what a summary of one of
 *  them shows has moved. */
export const thingsChanged = (changes: readonly CanvasChange[]): Set<string> =>
  new Set(
    changes.flatMap(({ resource, parents }) =>
      [resource, ...(parents ?? [])].flatMap((ref) =>
        ref ? [`${singularOf(ref.type)}:${ref.id}`] : []
      )
    )
  );

/** Whether an answer that read `relations`, about one initiative (`null`:
 *  every initiative its reader reaches), is stale after these changes: one of
 *  them is to a table it read, in that initiative or in the community's own. */
const readsChanged = (
  relations: Iterable<string>,
  initiativeId: number | null | undefined,
  changes: readonly CanvasChange[]
): boolean => {
  const read = new Set(relations);
  return changes.some(
    (change) =>
      change.resource !== undefined &&
      read.has(change.resource.type) &&
      (change.initiative_id == null ||
        initiativeId == null ||
        change.initiative_id === initiativeId)
  );
};

/** Whether a canvas's answer is stale after these changes: to a table a
 *  statement read, or to or in the thing a summary shows. */
export const canvasIsStale = (
  data: DashboardDataResponse | undefined,
  changes: readonly CanvasChange[]
): boolean => {
  if (data === undefined) return false;
  const things = thingsChanged(changes);
  return (
    readsChanged(
      Object.values(data.widgets).flatMap((entry) => entry.result?.relations ?? []),
      data.initiative_id,
      changes
    ) ||
    Object.values(data.widgets).some(
      ({ summary }) => summary && things.has(`${summary.thing.kind}:${summary.thing.id}`)
    )
  );
};

/** Whether one statement's answer, asked about `initiativeId`, is stale after
 *  these changes: what a widget's editor reads while writing it. */
export const answerIsStale = (
  data: QueryResponse | undefined,
  initiativeId: number | null,
  changes: readonly CanvasChange[]
): boolean => data !== undefined && readsChanged(data.relations, initiativeId, changes);
