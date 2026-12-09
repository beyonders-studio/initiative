/**
 * One installed plug-in, its connections, and the actions that change them.
 *
 * The detail read is per viewer: a member's own connect state comes back on
 * their request and nobody else's does, so there is no client-side filtering to
 * get wrong. Every mutation invalidates both this plug-in and the community's plug-in list,
 * because a connection change can flip whether the install still needs
 * configuring — which the list shows.
 */

import { keepPreviousData, useMutation, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import type {
  CommunityPluginConfigUpdateValues,
  CommunityPluginConnectStart,
  CommunityPluginConsentRead,
  CommunityPluginDetail,
  CommunityPluginUpgrade,
  ConsentAccess,
} from "@/api/generated/initiativeAPI.schemas";
import {
  blockMemberConnection,
  borrowCommunityPluginConnection,
  connectCommunityPlugin,
  declineCommunityPluginUpgrade,
  disconnectCommunityPlugin,
  getReadCommunityPluginSetupQueryKey,
  grantMyConsent,
  readCommunityPluginSetup,
  revokeAllMemberConnections,
  revokeAllMemberConsents,
  revokeMemberConnection,
  revokeMemberConsents,
  revokeMyConsent,
  submitCommunityPluginSetup,
  unblockMemberConnection,
  updateCommunityPluginConfig,
  updateCommunityPluginSetting,
  upgradeCommunityPlugin,
  useGetCommunityPlugin,
  useListCommunityPluginMembers,
  useReadCommunityPluginSetup,
} from "@/api/generated/plugins/plugins";
import { invalidate, q } from "@/api/query-keys";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useCommunityMutation } from "@/hooks/useApiMutation";
import { beginConnect } from "@/lib/appConnect";

/** An install whose entitlement is inactive is read again whenever this tab
 *  comes back, however fresh: the way to get it back is the billing portal,
 *  in another tab, and the statement that does arrives seconds after. */
export const useCommunityPluginDetail = (pluginId: number) =>
  useGetCommunityPlugin(useActiveCommunityId(), pluginId, {
    query: {
      refetchOnWindowFocus: (query) =>
        query.state.data?.entitlement?.active === false ? "always" : true,
    },
  });

/** Community admins only; the server refuses everyone else. */
/** One page of the members who connected to the plug-in or answered it. */
export const useCommunityPluginMembers = (pluginId: number, page: number, enabled: boolean) => {
  const communityId = useActiveCommunityId();
  return useListCommunityPluginMembers(
    communityId,
    pluginId,
    { page },
    { query: { placeholderData: keepPreviousData, enabled } }
  );
};

// Every mutation below refreshes the same three reads through the shared
// `() => invalidate(q.plugins())`, so a connection change cannot leave the settings page, the
// Members view and the sidebar disagreeing about what is configured — and a
// write from here refreshes exactly what a frame off the realtime bus does.

/** Values keyed by connection, then field. A key sent as `null` clears it; a
 *  key left out is untouched. The form shows a refusal itself, with what the
 *  plug-in said to fix. */
export const useUpdatePluginConfig = (pluginId: number) =>
  useCommunityMutation<CommunityPluginDetail, CommunityPluginConfigUpdateValues>({
    mutationFn: (communityId, values) =>
      updateCommunityPluginConfig(communityId, pluginId, { values }),
    invalidate: () => invalidate(q.plugins()),
  });

export interface PluginSettingValue {
  key: string;
  /** `null` clears a setting that is not unique. */
  value: string | null;
}

/** One of the install's settings. */
export const useUpdatePluginSetting = (pluginId: number) =>
  useCommunityMutation<CommunityPluginDetail, PluginSettingValue>({
    mutationFn: (communityId, { key, value }) =>
      updateCommunityPluginSetting(communityId, pluginId, key, { value }),
    invalidate: () => invalidate(q.plugins()),
    errorKey: "plugins:error",
  });

/** Apply the offered version; pass the seat's consent when it asks for more.
 *  `errorKey` is what a failure says; omit it where the caller reads the
 *  refusal itself. */
export const useUpgradePlugin = (pluginId: number, errorKey?: string) =>
  useCommunityMutation<CommunityPluginDetail, CommunityPluginUpgrade | undefined>(
    {
      mutationFn: (communityId, consent) => upgradeCommunityPlugin(communityId, pluginId, consent),
      errorKey,
    },
    // Refreshed on failure too: a refusal means the offer moved, and the panel
    // should show what is offered now.
    { onSettled: () => invalidate(q.plugins()) }
  );

/** Keep the pinned version and stop being asked about this one. */
export const useDeclinePluginUpgrade = (pluginId: number) => {
  const communityId = useActiveCommunityId();
  return useMutation<CommunityPluginDetail, unknown, string>({
    mutationFn: (version) => declineCommunityPluginUpgrade(communityId, pluginId, { version }),
    onSettled: () => invalidate(q.plugins()),
  });
};

export const useConnectPlugin = (pluginId: number) =>
  useCommunityMutation<CommunityPluginConnectStart, string>({
    mutationFn: async (communityId, connectionId) =>
      connectCommunityPlugin(communityId, pluginId, connectionId, await beginConnect()),
    invalidate: () => invalidate(q.plugins()),
    errorKey: "plugins:error",
  });

/** Connect a connection the plug-in uses another plug-in's for. The panel
 *  shows a refusal itself, with what the plug-in said to fix. */
export const useBorrowConnection = (pluginId: number) =>
  useCommunityMutation<CommunityPluginDetail, string>({
    mutationFn: (communityId, connectionId) =>
      borrowCommunityPluginConnection(communityId, pluginId, connectionId),
    invalidate: () => invalidate(q.plugins()),
  });

export const useDisconnectPlugin = (pluginId: number) =>
  useCommunityMutation<void, string>({
    mutationFn: (communityId, connectionId) =>
      disconnectCommunityPlugin(communityId, pluginId, connectionId),
    invalidate: () => invalidate(q.plugins()),
    errorKey: "plugins:error",
  });

/**
 * What a community connection's plug-in asks now in its setup, read while
 * `enabled`, and `ask`, which asks it afresh: what to open just after the
 * connection is made.
 */
export const usePluginSetup = (pluginId: number, connectionId: string, enabled: boolean) => {
  const communityId = useActiveCommunityId();
  const client = useQueryClient();
  const asked = useReadCommunityPluginSetup(communityId, pluginId, connectionId, {
    query: { enabled },
  });
  const ask = useCallback(
    () =>
      client.fetchQuery({
        queryKey: getReadCommunityPluginSetupQueryKey(communityId, pluginId, connectionId),
        queryFn: () => readCommunityPluginSetup(communityId, pluginId, connectionId),
        staleTime: 0,
      }),
    [client, communityId, pluginId, connectionId]
  );
  return { asked, ask };
};

/** A community connection's setup, answered. Its refusal is shown in the
 *  wizard, with what the plug-in said, so there is no toast; the connection's
 *  setup and summary are read again either way. */
export const useSubmitPluginSetup = (pluginId: number, connectionId: string) =>
  useCommunityMutation<void, Record<string, string>>({
    mutationFn: (communityId, answers) =>
      submitCommunityPluginSetup(communityId, pluginId, connectionId, { answers }),
    invalidate: () => invalidate(q.plugins()),
  });

export interface MemberConnectionTarget {
  userId: number;
  connectionId: string;
}

export const useRevokeMemberConnection = (pluginId: number) =>
  useCommunityMutation<void, MemberConnectionTarget>({
    mutationFn: (communityId, { userId, connectionId }) =>
      revokeMemberConnection(communityId, pluginId, userId, connectionId),
    invalidate: () => invalidate(q.plugins()),
    errorKey: "plugins:error",
  });

export const useBlockMemberConnection = (pluginId: number) =>
  useCommunityMutation<void, MemberConnectionTarget & { blocked: boolean }>({
    // One mutation for both directions: the button is a toggle, and splitting
    // it would mean two hooks that must stay in step about what "blocked" means.
    mutationFn: (communityId, { userId, connectionId, blocked }) =>
      blocked
        ? unblockMemberConnection(communityId, pluginId, userId, connectionId)
        : blockMemberConnection(communityId, pluginId, userId, connectionId),
    invalidate: () => invalidate(q.plugins()),
    errorKey: "plugins:error",
  });

export const useRevokeAllConnections = (pluginId: number) =>
  useCommunityMutation<void>({
    mutationFn: (communityId) => revokeAllMemberConnections(communityId, pluginId),
    invalidate: () => invalidate(q.plugins()),
    errorKey: "plugins:error",
  });

// --- acting as a member ------------------------------------------------------

/** A community admin ending every answer one member gave. There is deliberately
 *  no counterpart that gives one — governance runs one way here. */
export const useRevokeMemberConsents = (pluginId: number) =>
  useCommunityMutation<void, number>({
    mutationFn: (communityId, userId) => revokeMemberConsents(communityId, pluginId, userId),
    invalidate: () => invalidate(q.plugins()),
    errorKey: "plugins:error",
  });

/** Stop the plug-in acting as anybody, without uninstalling it. */
export const useRevokeAllConsents = (pluginId: number) =>
  useCommunityMutation<void>({
    mutationFn: (communityId) => revokeAllMemberConsents(communityId, pluginId),
    invalidate: () => invalidate(q.plugins()),
    errorKey: "plugins:error",
  });

export interface ConsentAnswer {
  consentId: number;
  access: ConsentAccess;
}

/** Answer one of the plug-in's requests to act as you. */
export const useGrantPluginConsent = (pluginId: number) => {
  const communityId = useActiveCommunityId();
  return useMutation<CommunityPluginConsentRead, unknown, ConsentAnswer>({
    mutationFn: ({ consentId, access }) =>
      grantMyConsent(communityId, pluginId, consentId, {
        access,
      }),
    onSuccess: () => invalidate(q.plugins()),
  });
};

/** Decline one, or withdraw what you allowed. */
export const useRevokePluginConsent = (pluginId: number) => {
  const communityId = useActiveCommunityId();
  return useMutation<void, unknown, number>({
    mutationFn: (consentId) => revokeMyConsent(communityId, pluginId, consentId),
    onSuccess: () => invalidate(q.plugins()),
  });
};
