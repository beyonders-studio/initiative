import { useMemo } from "react";

import type {
  InitiativePinRead,
  InitiativePinRef,
  InitiativeRead,
  ItemListInitiativePinRead,
} from "@/api/generated/initiativeAPI.schemas";
import {
  pinTool,
  setInitiativePins,
  unpinTool,
  useListInitiativePins,
} from "@/api/generated/initiatives/initiatives";
import { itemsOf } from "@/api/items";
import { invalidate, q } from "@/api/query-keys";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useCommunityMutation } from "@/hooks/useApiMutation";
import type { MutationOpts } from "@/types/mutation";
import type { QueryOpts } from "@/types/query";

// ── Queries ─────────────────────────────────────────────────────────────────

/**
 * The tools the initiatives pin to the sidebar, in each one's order: every
 * initiative's the reader can read, or one initiative's. The list is the
 * initiative's, the same for everyone in it, less the pins whose tool the
 * reader cannot open — the server leaves those out.
 */
export const useInitiativePins = (
  initiativeId?: number | null,
  options?: QueryOpts<ItemListInitiativePinRead>
) => {
  const communityId = useActiveCommunityId();
  return useListInitiativePins(
    communityId,
    initiativeId ? { initiative_id: initiativeId } : undefined,
    { query: { ...options, select: itemsOf } }
  );
};

/** Every initiative's pins, by initiative, each list in its order and without
 *  the archived ones, which the sidebar does not list. */
export const usePinsByInitiative = (options?: QueryOpts<ItemListInitiativePinRead>) => {
  const pins = useInitiativePins(null, options);
  return useMemo(() => {
    const map = new Map<number, InitiativePinRead[]>();
    for (const pin of pins.data ?? []) {
      if (pin.archived) continue;
      const list = map.get(pin.initiative_id) ?? [];
      list.push(pin);
      map.set(pin.initiative_id, list);
    }
    return map;
  }, [pins.data]);
};

/** Whether a tool is pinned in its initiative, and whether the reader may change
 *  that: whoever manages the initiative. */
export const useToolPin = (
  initiative: Pick<InitiativeRead, "id" | "can"> | null | undefined,
  kind: string,
  entityId: number | null | undefined
) => {
  const pins = useInitiativePins(initiative?.id ?? null, {
    enabled: Boolean(initiative?.id && initiative.can.manage),
  });
  const pinned = (pins.data ?? []).some(
    (pin) => pin.entity_type === kind && pin.entity_id === entityId
  );
  return { pinned, canPin: Boolean(initiative?.can.manage) };
};

// ── Mutations ───────────────────────────────────────────────────────────────

const pinsChanged = () => invalidate(q.initiativePins());

interface PinTarget {
  initiativeId: number;
  kind: string;
  entityId: number;
}

/** Pin a tool to its initiative's sidebar, after its other pins. */
export const usePinTool = (options?: MutationOpts<InitiativePinRead[], PinTarget>) =>
  useCommunityMutation<InitiativePinRead[], PinTarget>(
    {
      mutationFn: (communityId, { initiativeId, kind, entityId }) =>
        pinTool(communityId, initiativeId, kind, entityId).then(itemsOf),
      invalidate: pinsChanged,
      errorKey: "initiatives:pins.pinError",
    },
    options
  );

/** Unpin a tool from its initiative's sidebar. */
export const useUnpinTool = (options?: MutationOpts<InitiativePinRead[], PinTarget>) =>
  useCommunityMutation<InitiativePinRead[], PinTarget>(
    {
      mutationFn: (communityId, { initiativeId, kind, entityId }) =>
        unpinTool(communityId, initiativeId, kind, entityId).then(itemsOf),
      invalidate: pinsChanged,
      errorKey: "initiatives:pins.unpinError",
    },
    options
  );

interface PinsWrite {
  initiativeId: number;
  pins: InitiativePinRef[];
}

/** Make the listed tools the initiative's pins, in that order. */
export const useSetInitiativePins = (options?: MutationOpts<InitiativePinRead[], PinsWrite>) =>
  useCommunityMutation<InitiativePinRead[], PinsWrite>(
    {
      mutationFn: (communityId, { initiativeId, pins }) =>
        setInitiativePins(communityId, initiativeId, { pins }).then(itemsOf),
      invalidate: pinsChanged,
      errorKey: "initiatives:pins.saveError",
    },
    options
  );
