/**
 * What a dashboard's controls are set to, for the widgets drawn under them,
 * and what its control settings read.
 *
 * A dashboard's page provides the picks; anything else that draws widgets (a
 * document, a spreadsheet, the picker's preview) provides nothing, and its
 * widgets read as if there were no control to follow. The picks are the
 * reader's own, held in the address bar and nowhere else: a canvas asks for
 * them by name and the server reads them into the statements that follow them.
 */

import { useQueries, useQuery } from "@tanstack/react-query";
import { createContext, useContext } from "react";

import { getReadFieldCatalogQueryOptions } from "@/api/generated/fields/fields";
import type { ControlPicks, QueryFollowRequest } from "@/api/generated/initiativeAPI.schemas";
import { followControl } from "@/api/generated/query/query";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { type DashboardControl, filterField } from "@/lib/widgets/definition";

export interface DashboardControlsValue {
  /** The controls the dashboard holds. */
  controls: readonly DashboardControl[];
  /** What the reader picked; an empty object starts every control on its
   *  saved value and every Filter at All. */
  picks: ControlPicks;
}

const DashboardControlsContext = createContext<DashboardControlsValue | null>(null);

export const DashboardControlsProvider = DashboardControlsContext.Provider;

export const useDashboardControls = (): DashboardControlsValue | null =>
  useContext(DashboardControlsContext);

const FOREVER = {
  staleTime: Number.POSITIVE_INFINITY,
  gcTime: Number.POSITIVE_INFINITY,
} as const;

/** The key each Filter's picks are sent under, by the Filter's id: read off
 *  its field's description, which the server says it with. A Filter whose
 *  field is not described yet is absent. */
export const useFilterKeys = (controls: readonly DashboardControl[]): Map<string, string> => {
  const communityId = useActiveCommunityId();
  const filters = controls.filter((control) => control.type === "filter");
  return useQueries({
    queries: filters.map((control) =>
      getReadFieldCatalogQueryOptions(communityId, filterField(control).dataset, {
        query: FOREVER,
      })
    ),
    combine: (results) =>
      new Map(
        results.flatMap((result, index) => {
          const control = filters[index] as DashboardControl;
          const { field } = filterField(control);
          const key = result.data?.fields.find((spec) => spec.name === field)?.filter_key;
          return key ? [[control.id, key] as const] : [];
        })
      ),
  });
};

/** What each widget's statement could follow one control by, and follows it
 *  by now. Read only, so asked again only when a statement changes. */
export const useControlFollowing = (request: QueryFollowRequest | null) => {
  const communityId = useActiveCommunityId();
  return useQuery({
    queryKey: ["query", "follow", communityId, request],
    queryFn: () => followControl(communityId, request as QueryFollowRequest),
    enabled: request !== null && request.widgets.length > 0,
    staleTime: Number.POSITIVE_INFINITY,
  });
};
