/**
 * What every initiative-settings screen needs to know before it renders: which
 * initiative is being configured, whether it exists, and what this reader may
 * do to it.
 *
 * The settings sections are separate routes, so each one resolves this for
 * itself rather than receiving it through the layout — it is a cached query, so
 * asking again costs nothing and no page depends on props it can't see in its
 * own file.
 */

import { useParams } from "@tanstack/react-router";

import type { InitiativeRead } from "@/api/generated/initiativeAPI.schemas";
import { useCommunities } from "@/hooks/useCommunities";
import { useInitiative } from "@/hooks/useInitiatives";

export interface InitiativeSettingsContext {
  /** The id from the path; 0 when the path doesn't carry a usable one. */
  initiativeId: number;
  hasValidInitiativeId: boolean;
  /** The initiative, once it has landed and it is one the reader may see. */
  initiative: InitiativeRead | null;
  isLoading: boolean;
  isCommunityAdmin: boolean;
  /** Manage the roster, roles, details — the standing every section requires. */
  canManageMembers: boolean;
  /** Answer its join requests: a manager, or a role given the permission,
   *  who sees the requests and nothing else of its settings. */
  answersJoinRequests: boolean;
  /** Deleting is the community admin's alone, even among managers. */
  canDeleteInitiative: boolean;
}

export function useInitiativeSettings(): InitiativeSettingsContext {
  const { initiativeId: initiativeIdParam } = useParams({ strict: false }) as {
    initiativeId?: string;
  };
  const parsedInitiativeId = Number(initiativeIdParam);
  const hasValidInitiativeId = Boolean(initiativeIdParam) && Number.isFinite(parsedInitiativeId);
  const initiativeId = hasValidInitiativeId ? parsedInitiativeId : 0;

  const { activeCommunity } = useCommunities();
  // Addressed by id, not picked out of the caller's own list: a community admin
  // reaches every initiative in their community whether or not they have joined it,
  // and the endpoint answers 404 to anyone the row is not visible to.
  const initiativeQuery = useInitiative(hasValidInitiativeId ? initiativeId : null);
  const initiative = initiativeQuery.data ?? null;

  const isCommunityAdmin = Boolean(activeCommunity?.can.administer_content);

  return {
    initiativeId,
    hasValidInitiativeId,
    initiative,
    isLoading: initiativeQuery.isLoading,
    isCommunityAdmin,
    canManageMembers: Boolean(initiative?.can.manage),
    answersJoinRequests: Boolean(initiative?.can.answer_join_requests),
    canDeleteInitiative: Boolean(isCommunityAdmin),
  };
}
