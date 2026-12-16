import { useCallback, useMemo } from "react";
import { useTranslation } from "react-i18next";

import {
  assignCustomRole,
  createCustomRole,
  deleteCustomRole,
  updateCustomRole,
  useListCustomRoleHolders,
  useListCustomRoles,
  useReadHeldSurfaces,
} from "@/api/generated/custom-roles/custom-roles";
import {
  AdminSurface,
  type CustomRoleCreate,
  type CustomRoleRead,
  type CustomRoleUpdate,
} from "@/api/generated/initiativeAPI.schemas";
import records from "@/api/generated/tools.json";
import { itemsOf } from "@/api/items";
import { invalidate, q } from "@/api/query-keys";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useCommunityMutation } from "@/hooks/useApiMutation";
import { type CommunityEntry, useCommunities } from "@/hooks/useCommunities";
import { toast } from "@/lib/mascotToast";

/** Every part of running a community, in the order the editor lists them. */
export const ADMIN_SURFACES: readonly AdminSurface[] = Object.values(AdminSurface);

/** The parts a role on the member rung may hold, as the backend's
 *  `MEMBER_ROLE_SURFACES` derives them from the tool records. */
export const MEMBER_ROLE_SURFACES = records.member_role_surfaces as readonly AdminSurface[];

/** The parts a live settings grant answers for, at the rung it lends: the
 *  community's own configuration routes. */
const SETTINGS_GRANT_SURFACES: readonly AdminSurface[] = [
  AdminSurface.profile,
  AdminSurface.invites,
  AdminSurface.members,
  AdminSurface.usage,
  AdminSurface.roles,
];

/** The community's custom roles. Anybody in it may read them. */
export const useCustomRoles = (options?: { enabled?: boolean }) => {
  const communityId = useActiveCommunityId();
  return useListCustomRoles(communityId, {
    query: { enabled: communityId > 0 && (options?.enabled ?? true), select: itemsOf },
  });
};

/** Who holds which custom role. */
export const useCustomRoleHolders = (options?: { enabled?: boolean }) => {
  const communityId = useActiveCommunityId();
  return useListCustomRoleHolders(communityId, {
    query: { enabled: communityId > 0 && (options?.enabled ?? true), select: itemsOf },
  });
};

export interface HeldSurfaces {
  /** Whether the server's answer is still on its way. */
  isLoading: boolean;
  /** Whether the reader holds `surface` in the community. */
  holds: (surface: AdminSurface) => boolean;
  /** Whether the reader holds one installed plug-in's community permission. */
  holdsPluginPermission: (installId: number, permission: string) => boolean;
  /** Whether the reader holds any part of running it. */
  holdsAny: boolean;
  /** Whether the reader may change what they hold, not only read it. */
  writes: boolean;
  /** Whether the reader may make or unmake an admin, or remove one: holding
   *  every part, as the admin rung does, or on a settings grant. */
  managesAdmins: boolean;
  /** Whether the reader may give `role`: it holds nothing the reader lacks,
   *  and a role on the admin rung only for an admin. */
  gives: (role: CustomRoleRead) => boolean;
  /** Whether the reader may take `role` off its holders: as giving it, and
   *  an admin's role, which gives its holder everything back, only for
   *  somebody who may make an admin. */
  takesOff: (role: CustomRoleRead) => boolean;
}

/**
 * The parts of running a community the reader holds, and the plug-ins'
 * community permissions: every one for an admin with no custom role, a role's
 * otherwise, none for a plain member. A live settings grant answers for the
 * configuration parts at the rung it lends, and gives any plug-in permission.
 *
 * Until the server answers (or where it cannot), the rung answers: an admin
 * holds every part, a member none. A caller that must not show an admin a part
 * their role takes away waits for `isLoading` to clear.
 *
 * `community` defaults to the active one.
 */
export const useHeldSurfaces = (
  community?: CommunityEntry | null,
  options?: { enabled?: boolean }
): HeldSurfaces => {
  const { activeCommunity } = useCommunities();
  const entry = community === undefined ? activeCommunity : community;
  const communityId = entry?.id ?? 0;
  // A community reached only by a grant has no membership to hold a role by.
  const asked = communityId > 0 && entry?.accessType !== "grant" && (options?.enabled ?? true);
  const query = useReadHeldSurfaces(communityId, {
    query: {
      enabled: asked,
      // Never another community's answer while this one's is on its way.
      placeholderData: undefined,
    },
  });

  const administers = Boolean(entry?.can.administer);
  const configures = Boolean(entry?.can.configure);
  const lent = Boolean(entry?.grantSettingsLevel);
  const rungAnswer = entry?.can.administer_content && entry.accessType !== "grant";
  const own = useMemo<readonly AdminSurface[]>(
    () => query.data?.surfaces ?? (rungAnswer ? ADMIN_SURFACES : []),
    [query.data, rungAnswer]
  );
  const holds = useCallback(
    (surface: AdminSurface) =>
      own.includes(surface) || (lent && SETTINGS_GRANT_SURFACES.includes(surface)),
    [own, lent]
  );
  const ownPlugins = query.data ? (query.data.plugin_permissions ?? []) : null;
  const holdsPluginPermission = useCallback(
    (installId: number, permission: string) =>
      lent ||
      (ownPlugins === null
        ? Boolean(rungAnswer)
        : ownPlugins.some((one) => one.install_id === installId && one.permission === permission)),
    [ownPlugins, lent, rungAnswer]
  );
  const holdsAny = ADMIN_SURFACES.some(holds);
  // What the server allows, so nobody is offered a change it must refuse. A
  // settings grant answers for itself.
  const managesAdmins = lent || ADMIN_SURFACES.every(holds);
  const gives = useCallback(
    (role: CustomRoleRead) =>
      lent ||
      (role.surfaces.every(holds) &&
        (role.plugin_permissions ?? []).every((one) =>
          holdsPluginPermission(one.install_id, one.permission)
        ) &&
        (role.base_rung !== "admin" || administers)),
    [lent, holds, holdsPluginPermission, administers]
  );
  const takesOff = useCallback(
    (role: CustomRoleRead) => gives(role) && (role.base_rung !== "admin" || managesAdmins),
    [gives, managesAdmins]
  );
  return {
    isLoading: asked && query.isPending,
    holds,
    holdsPluginPermission,
    holdsAny,
    // The admin rung writes where the server says it may; a member writes
    // what their role gives them.
    writes: configures || (!administers && own.length > 0),
    managesAdmins,
    gives,
    takesOff,
  };
};

export const useCreateCustomRole = () => {
  const { t } = useTranslation("settings");
  return useCommunityMutation({
    mutationFn: (communityId: number, data: CustomRoleCreate) =>
      createCustomRole(communityId, data),
    invalidate: () => {
      toast.success(t("customRoles.created"));
      return invalidate(q.customRoles());
    },
    errorKey: "settings:customRoles.createError",
  });
};

export const useUpdateCustomRole = () => {
  const { t } = useTranslation("settings");
  return useCommunityMutation({
    mutationFn: (
      communityId: number,
      { roleId, data }: { roleId: number; data: CustomRoleUpdate }
    ) => updateCustomRole(communityId, roleId, data),
    invalidate: () => {
      toast.success(t("customRoles.updated"));
      // The reader may hold the role they changed, and with it plug-in pages.
      return invalidate(q.customRoles(), q.plugins());
    },
    errorKey: "settings:customRoles.updateError",
  });
};

export const useDeleteCustomRole = () => {
  const { t } = useTranslation("settings");
  return useCommunityMutation({
    mutationFn: (communityId: number, roleId: number) => deleteCustomRole(communityId, roleId),
    invalidate: () => {
      toast.success(t("customRoles.deleted"));
      return invalidate(q.customRoles(), q.plugins());
    },
    errorKey: "settings:customRoles.deleteError",
  });
};

/** Give a member a custom role in place of theirs, or take theirs off (`null`). */
export const useAssignCustomRole = () => {
  const { t } = useTranslation("settings");
  return useCommunityMutation({
    mutationFn: (
      communityId: number,
      { userId, roleId }: { userId: number; roleId: number | null }
    ) => assignCustomRole(communityId, userId, { role_id: roleId }),
    invalidate: () => {
      toast.success(t("customRoles.assigned"));
      return invalidate(q.customRoles(), q.plugins());
    },
    errorKey: "settings:customRoles.assignError",
  });
};
