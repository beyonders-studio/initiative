import { useRouter } from "@tanstack/react-router";
import {
  Copy,
  CreditCard,
  GripVertical,
  LogOut,
  Plus,
  Settings,
  UserPlus,
  Users,
} from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { createCommunityInvite } from "@/api/generated/communities/communities";
import { AdminSurface, type CommunityRead } from "@/api/generated/initiativeAPI.schemas";
import { invalidate, q } from "@/api/query-keys";
import { InitiativeMark } from "@/components/icons/InitiativeMark";
import { useApiMutation } from "@/hooks/useApiMutation";
import { useBillingPortal } from "@/hooks/useBillingPortal";
import { useCommunities } from "@/hooks/useCommunities";
import { useServerUrl } from "@/hooks/useCopyLink";
import { useHeldSurfaces } from "@/hooks/useCustomRoles";
import { holdsBillingSeat } from "@/lib/billingSummary";
import { toast } from "@/lib/mascotToast";
import { ContextMenu, ContextMenuContent, ContextMenuTrigger } from "@/ui/context-menu";
import { DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator } from "@/ui/dropdown-menu";

import { LeaveCommunityDialog } from "./LeaveCommunityDialog";

interface CommunityContextMenuProps {
  community: CommunityRead;
  children: ReactNode;
  /**
   * When provided, the menu offers a "Reorder communities" action. Touch devices
   * have no drag affordance of their own (press-and-hold belongs to this
   * menu), so this is the way in to reorder mode there.
   */
  onReorder?: () => void;
}

export const CommunityContextMenu = ({
  community,
  children,
  onReorder,
}: CommunityContextMenuProps) => {
  const router = useRouter();
  const { t } = useTranslation(["communities", "nav"]);
  const { switchCommunity, activeCommunityId } = useCommunities();
  const { canSell, openPortal } = useBillingPortal();
  const toUrl = useServerUrl();
  const [leaveDialogOpen, setLeaveDialogOpen] = useState(false);

  // A suspended community offers nothing to open, and its membership cannot
  // change until the platform lifts the suspension.
  const closed = !community.can.enter;
  // What the reader runs here, a custom role included: asked when the menu
  // opens, rather than for every community in the list.
  const [menuOpen, setMenuOpen] = useState(false);
  const held = useHeldSurfaces(community, { enabled: menuOpen && !closed });
  const runsAnyPart = community.can.administer || held.holdsAny;
  // A community at its seat cap mints no invite (the server refuses), so the item
  // says so rather than handing back an error toast. Both fields are
  // admin-only on the payload, and null max_users means uncapped.
  const atUserLimit = community.max_users != null && community.member_count >= community.max_users;
  // Where a billing portal exists the cap travels with the plan, so a full
  // community leads there — for the seat, which is who the portal answers. An
  // ordinary admin, or anyone where nothing may be sold, sees the plain
  // "community is full" wording instead.
  const upgradeForSeats = atUserLimit && canSell && community.can.seat;

  const copyInvite = useApiMutation(
    {
      mutationFn: async () => {
        const data = await createCommunityInvite(community.id, {});
        void invalidate(q.communityInvites(community.id));
        await navigator.clipboard.writeText(toUrl(`/invite/${encodeURIComponent(data.code)}`));
      },
      errorKey: "communities:failedToCreateInvite",
    },
    { onSuccess: () => toast.success(t("inviteLinkCopied")) }
  );

  const handleInviteMembers = () => {
    if (copyInvite.isPending || atUserLimit) return;
    copyInvite.mutate();
  };

  const handleViewMembers = async () => {
    if (community.id !== activeCommunityId) {
      await switchCommunity(community.id);
    }
    router.navigate({
      to: "/c/$communityId/members",
      params: { communityId: String(community.id) },
    });
  };

  const handleViewInitiatives = async () => {
    if (community.id !== activeCommunityId) {
      await switchCommunity(community.id);
    }
    router.navigate({ to: "/c/$communityId", params: { communityId: String(community.id) } });
  };

  const handleCommunitySettings = async () => {
    // Switch to this community first if not active, then navigate to settings
    if (community.id !== activeCommunityId) {
      await switchCommunity(community.id);
    }
    router.navigate({
      to: "/c/$communityId/settings",
      params: { communityId: String(community.id) },
    });
  };

  const handleCreateInitiative = async () => {
    // Switch to this community first if not active; the community home holds the
    // initiatives list, and `create` opens its create dialog on arrival.
    if (community.id !== activeCommunityId) {
      await switchCommunity(community.id);
    }
    router.navigate({
      to: "/c/$communityId",
      params: { communityId: String(community.id) },
      search: { create: "true" },
    });
  };

  const inviteLabel = upgradeForSeats
    ? t("inviteMembersUpgrade")
    : atUserLimit
      ? t("inviteMembersCommunityFull")
      : t("inviteMembers");

  const handleCopyCommunityId = () => {
    navigator.clipboard.writeText(String(community.id));
    toast.success(t("communityIdCopied"));
  };

  return (
    <>
      <ContextMenu onOpenChange={setMenuOpen}>
        <ContextMenuTrigger>{children}</ContextMenuTrigger>
        <ContextMenuContent className="w-48">
          <DropdownMenuLabel className="truncate">{community.name}</DropdownMenuLabel>
          {closed ? null : (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem onClick={handleViewInitiatives}>
                <InitiativeMark />
                {t("viewInitiatives")}
              </DropdownMenuItem>
              <DropdownMenuItem onClick={handleViewMembers}>
                <Users />
                {t("viewMembers")}
              </DropdownMenuItem>
            </>
          )}
          {runsAnyPart && !closed && (
            <>
              <DropdownMenuSeparator />
              {held.writes && held.holds("invites") && (
                <DropdownMenuItem
                  onClick={
                    upgradeForSeats
                      ? () => void openPortal(community.id, "upgrade")
                      : handleInviteMembers
                  }
                  disabled={copyInvite.isPending || (atUserLimit && !upgradeForSeats)}
                >
                  <UserPlus />
                  {copyInvite.isPending ? t("creatingInvite") : inviteLabel}
                </DropdownMenuItem>
              )}
              {held.holds(AdminSurface.initiatives) && (
                <DropdownMenuItem onClick={handleCreateInitiative}>
                  <Plus />
                  {t("createInitiative")}
                </DropdownMenuItem>
              )}
              <DropdownMenuItem onClick={handleCommunitySettings}>
                <Settings />
                {t("nav:communitySettings")}
              </DropdownMenuItem>
              {/* The portal is where every change to the plan is made — this
                  only opens it. The seat's own holder's, which is who the
                  portal answers; never a grantee lent the seat. */}
              {canSell && holdsBillingSeat(community) && (
                <DropdownMenuItem onClick={() => void openPortal(community.id, "manage")}>
                  <CreditCard />
                  {t("usagePanel.manageBilling")}
                </DropdownMenuItem>
              )}
            </>
          )}
          <DropdownMenuSeparator />
          {onReorder ? (
            <DropdownMenuItem onClick={onReorder}>
              <GripVertical />
              {t("reorderCommunities")}
            </DropdownMenuItem>
          ) : null}
          <DropdownMenuItem onClick={handleCopyCommunityId}>
            <Copy />
            {t("copyCommunityId")}
          </DropdownMenuItem>
          {closed ? null : (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                onClick={() => setLeaveDialogOpen(true)}
                className="text-destructive focus:text-destructive"
              >
                <LogOut />
                {t("leaveCommunity")}
              </DropdownMenuItem>
            </>
          )}
        </ContextMenuContent>
      </ContextMenu>
      <LeaveCommunityDialog
        community={community}
        open={leaveDialogOpen}
        onOpenChange={setLeaveDialogOpen}
      />
    </>
  );
};
