import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  createCommunityInvite,
  deleteCommunityInvite,
  useListCommunityInvites,
} from "@/api/generated/communities/communities";
import type { CommunityInviteCreate } from "@/api/generated/initiativeAPI.schemas";
import { itemsOf } from "@/api/items";
import { getErrorMessage } from "@/lib/errorMessage";

/** A link's own limits, as the invite forms ask for them. 0 means none. */
export interface InviteLinkLimits {
  maxUses: number;
  expiresDays: number;
}

/** An invite just made: its code, and the address it is for, if it has one. */
export interface NewInvite {
  communityId: number;
  inviteId: number;
  code: string;
  email?: string;
}

/**
 * A community's invites, and making and deleting them — the member invites on
 * Settings › Users and the guest invites on Settings › Guests.
 *
 * The codes of invites just made are kept to show once, as only their hashes
 * are stored, and only in the community they were made for; deleting an invite
 * drops its code.
 */
export const useCommunityInvites = (communityId: number | null, enabled: boolean) => {
  const { t } = useTranslation("communities");
  const query = useListCommunityInvites(communityId ?? 0, {
    query: { enabled: enabled && communityId !== null, select: itemsOf },
  });
  // What the last create or delete reported; a failed load is the query's own.
  const [actionError, setActionError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [newInvites, setNewInvites] = useState<NewInvite[]>([]);

  /**
   * Make an invite, or one for each of `emails`, and answer how many were
   * made. It stops at the first refusal, keeping the ones before it.
   */
  const create = async (
    { maxUses, expiresDays }: InviteLinkLimits,
    extra?: Pick<CommunityInviteCreate, "guest_days" | "grants">,
    emails?: string[]
  ): Promise<number> => {
    if (!communityId) return 0;
    setSubmitting(true);
    setActionError(null);
    let made = 0;
    try {
      for (const email of emails ?? [undefined]) {
        const created = await createCommunityInvite(communityId, {
          max_uses: maxUses > 0 ? maxUses : null,
          expires_at:
            expiresDays > 0
              ? new Date(Date.now() + expiresDays * 24 * 60 * 60 * 1000).toISOString()
              : null,
          ...extra,
          ...(email ? { invitee_email: email } : {}),
        });
        made += 1;
        setNewInvites((shown) => [
          ...shown,
          { communityId, inviteId: created.id, code: created.code, email },
        ]);
      }
    } catch (error) {
      console.error(error);
      setActionError(getErrorMessage(error, "communities:users.unableToCreateInvite"));
    }
    if (made) await query.refetch();
    setSubmitting(false);
    return made;
  };

  const remove = async (inviteId: number) => {
    if (!communityId) return;
    setActionError(null);
    try {
      await deleteCommunityInvite(communityId, inviteId);
      setNewInvites((shown) => shown.filter((invite) => invite.inviteId !== inviteId));
      await query.refetch();
    } catch (error) {
      console.error(error);
      setActionError(t("users.unableToDeleteInvite"));
    }
  };

  return {
    invites: query.data ?? [],
    isLoading: query.isLoading,
    error: actionError ?? (query.isError ? t("users.unableToLoadInvites") : null),
    submitting,
    newInvites: newInvites.filter((invite) => invite.communityId === communityId),
    create,
    remove,
    refresh: () => {
      setActionError(null);
      void query.refetch();
    },
  };
};
