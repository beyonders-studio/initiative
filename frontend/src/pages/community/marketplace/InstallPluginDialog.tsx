/**
 * Adding a plug-in to the community, with the seat's consent.
 *
 * A plug-in belongs to the community, so there is no initiative to choose for it the
 * way there is for a dashboard. What the seat does choose is on this one
 * screen, and is confirmed once:
 *
 * 1. **What it can reach.** Each scope the plug-in asks for, as a plain sentence.
 *    Everything this server allows starts ticked, except a standing (acting as
 *    a moderator or an admin), which the seat ticks itself; a scope it does
 *    not allow is shown disabled, with the reason.
 * 2. **Where it appears.** Only for a plug-in with a page inside initiatives, or
 *    fields, sections or actions on items: every current initiative, or the
 *    ones picked here.
 * 3. **Who can use it.** Nothing to choose: each permission the plug-in
 *    declares, with whether members start with it and where it is changed
 *    afterwards, an initiative's on its Roles page and the community's on the
 *    community's.
 * 4. **Which plug-ins can use it.** The ones already here that ask to, all
 *    ticked to start. A plug-in is never asked about using one the community
 *    does not have, so this is where that question comes up.
 *
 * The server installs, grants and places in one transaction, under the same
 * checks the plug-in's settings apply afterwards. A plug-in that declares
 * something to connect then asks for it on a second screen, the one its
 * "Needs setup" badge and its gear in the sidebar open later.
 *
 * Community admins only. The server enforces that; this hides the action rather
 * than offering one that would be refused.
 */

import { useNavigate } from "@tanstack/react-router";
import { Download } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  CommunityPluginRead,
  MarketplaceListingDetail,
} from "@/api/generated/initiativeAPI.schemas";
import { PluginHelp } from "@/components/plugins/PluginHelp";
import { PluginConnectBody } from "@/components/plugins/PluginSettingsDialog";
import { useInstallCommunityPlugin } from "@/hooks/useCommunityPlugins";
import { useCommunityInitiatives } from "@/hooks/useInitiatives";
import { useCommunityPath } from "@/lib/communityUrl";
import { listingShownHere } from "@/lib/marketplaceCuration";
import { toast } from "@/lib/mascotToast";
import { STANDING_SCOPES, scopeSentence, toggleScope } from "@/lib/pluginScopes";
import {
  communityPluginPath,
  declaredPages,
  isToolPlugin,
  permissionName,
  pluginHasConnections,
  pluginPermissions,
} from "@/lib/pluginSurfaces";
import type { DialogProps } from "@/types/dialog";
import { Button } from "@/ui/button";
import { Checkbox } from "@/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { Label } from "@/ui/label";
import { SkeletonLines, SkeletonRegion } from "@/ui/page-skeletons";
import { RadioGroup, RadioGroupItem } from "@/ui/radio-group";

import { ListingProvenance } from "./ListingProvenance";

export interface InstallPluginDialogProps extends DialogProps {
  listing: MarketplaceListingDetail;
  /** Where to go once installed, in place of the plug-in's own page: the
   *  sign-in that sent the seat here to add it. */
  next?: string | null;
}

export function InstallPluginDialog({
  listing,
  open,
  onOpenChange,
  next,
}: InstallPluginDialogProps) {
  const { t, i18n } = useTranslation(["plugins", "common", "nav"]);
  const navigate = useNavigate();
  const gp = useCommunityPath();

  const requested = listing.requested_scopes ?? [];
  const grantable = new Set(listing.grantable_scopes ?? []);
  // A page inside initiatives, or fields, sections or actions on items.
  const placesInInitiatives = listing.has_initiative_surfaces ?? false;
  const hasPage = declaredPages(listing.definition, "initiative").length > 0;
  // A plug-in reaches content only in the initiatives it is placed in, so one
  // that asks for any access is placed too, whether or not it has a page.
  const placeable = placesInInitiatives || requested.length > 0;
  const permissions = pluginPermissions(listing.definition);

  // Installed, and waiting on what it needs connected.
  const [installed, setInstalled] = useState<CommunityPluginRead | null>(null);
  // Every scope the server allows starts ticked, bar a standing; the seat
  // unticks, and ticks a standing itself.
  const [scopes, setScopes] = useState<string[]>(() =>
    requested.filter((scope) => grantable.has(scope) && !STANDING_SCOPES.has(scope))
  );
  const [where, setWhere] = useState<"all" | "some">("all");
  const [picked, setPicked] = useState<number[]>([]);
  const callers = listing.callers ?? [];
  const [allowedCallers, setAllowedCallers] = useState<number[]>(() =>
    callers.map((caller) => caller.id)
  );
  const install = useInstallCommunityPlugin();

  const submit = () =>
    install.mutate(
      {
        listing_uid: listing.uid,
        granted_scopes: scopes,
        placements: !placeable ? [] : where === "all" ? "all" : picked,
        callers: allowedCallers,
      },
      {
        onSuccess: (plugin) => {
          toast.success(t("plugins:install.done", { name: plugin.name }));
          if (pluginHasConnections(plugin.definition)) setInstalled(plugin);
          else finish(plugin);
        },
      }
    );

  const finish = (plugin: CommunityPluginRead) => {
    onOpenChange(false);
    if (next) {
      navigate({ href: next });
      return;
    }
    // Straight to what it created, when it created something reachable.
    const path = communityPluginPath(plugin);
    if (path) navigate({ to: gp(path) });
  };

  if (installed) {
    return (
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent>
          <DialogHeader>
            <div className="flex items-center gap-2 pr-6">
              <DialogTitle>
                {t("plugins:install.connectTitle", { name: installed.name })}
              </DialogTitle>
              <div className="ml-auto">
                <PluginHelp definition={installed.definition} name={installed.name} />
              </div>
            </div>
            <DialogDescription>{t("plugins:install.connectDescription")}</DialogDescription>
          </DialogHeader>
          <PluginConnectBody pluginId={installed.id} />
          <DialogFooter>
            <Button onClick={() => finish(installed)}>{t("common:done")}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    );
  }

  // Only the catalogue this app shows can be installed from it.
  if (!listingShownHere(listing)) return null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t("plugins:install.title", { name: listing.name })}</DialogTitle>
          <DialogDescription>{t("plugins:install.description")}</DialogDescription>
        </DialogHeader>

        {/* A plug-in reaches the whole community, so who wrote it is said here too —
            the same sentence the card and the listing page showed. */}
        <ListingProvenance listing={listing} />

        {requested.length > 0 && (
          <section className="space-y-2" aria-labelledby="install-plugin-reach">
            <h3 id="install-plugin-reach" className="font-medium text-sm">
              {t("plugins:install.reachTitle")}
            </h3>
            <ul className="space-y-2">
              {requested.map((scope) => {
                const allowed = grantable.has(scope);
                const id = `install-scope-${scope.replace(":", "-")}`;
                return (
                  <li key={scope} className="flex items-start gap-2">
                    <Checkbox
                      id={id}
                      checked={scopes.includes(scope)}
                      disabled={!allowed || install.isPending}
                      onCheckedChange={(state) =>
                        setScopes((current) =>
                          toggleScope(current, scope, state === true, grantable)
                        )
                      }
                    />
                    <div className="space-y-0.5">
                      <Label htmlFor={id} className="font-normal">
                        {scopeSentence(scope, t, listing.plugin_names)}
                      </Label>
                      {!allowed && (
                        <p className="text-muted-foreground text-xs">
                          {t("plugins:scopes.notAllowed")}
                        </p>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          </section>
        )}

        {placeable && (
          <section className="space-y-2" aria-labelledby="install-plugin-where">
            <div>
              <h3 id="install-plugin-where" className="font-medium text-sm">
                {t("plugins:install.whereTitle")}
              </h3>
              <p className="text-muted-foreground text-xs">
                {t(
                  isToolPlugin(listing.definition)
                    ? "plugins:install.whereDescriptionTool"
                    : hasPage
                      ? "plugins:install.whereDescription"
                      : "plugins:install.whereDescriptionNoPage"
                )}
              </p>
            </div>
            <RadioGroup
              value={where}
              onValueChange={(value) => setWhere(value === "some" ? "some" : "all")}
              className="space-y-2"
            >
              <div className="flex items-center gap-2">
                <RadioGroupItem value="all" id="install-plugin-where-all" />
                <Label htmlFor="install-plugin-where-all" className="font-normal">
                  {t("plugins:placement.all")}
                </Label>
              </div>
              <div className="flex items-center gap-2">
                <RadioGroupItem value="some" id="install-plugin-where-some" />
                <Label htmlFor="install-plugin-where-some" className="font-normal">
                  {t("plugins:placement.some")}
                </Label>
              </div>
            </RadioGroup>
            {where === "some" && <InitiativePicker picked={picked} onChange={setPicked} />}
          </section>
        )}

        <section className="space-y-2" aria-labelledby="install-plugin-who">
          <h3 id="install-plugin-who" className="font-medium text-sm">
            {t("plugins:install.whoTitle")}
          </h3>
          <ul className="space-y-2">
            {permissions.map((permission) => (
              <li key={`${permission.level}:${permission.id}`} className="space-y-0.5">
                <p className="text-sm">{permissionName(permission, i18n.language, t)}</p>
                <p className="text-muted-foreground text-xs">
                  {t(
                    permission.level === "community"
                      ? "plugins:install.permissions.community"
                      : permission.members
                        ? "plugins:install.permissions.initiativeMembers"
                        : "plugins:install.permissions.initiativeManagers"
                  )}
                </p>
              </li>
            ))}
          </ul>
        </section>

        {callers.length > 0 && (
          <section className="space-y-2" aria-labelledby="install-plugin-callers">
            <div>
              <h3 id="install-plugin-callers" className="font-medium text-sm">
                {t("plugins:install.callersTitle")}
              </h3>
              <p className="text-muted-foreground text-xs">
                {t("plugins:install.callersDescription", { name: listing.name })}
              </p>
            </div>
            <div className="space-y-2">
              {callers.map((caller) => (
                <div key={caller.id} className="flex items-center gap-2">
                  <Checkbox
                    id={`install-plugin-caller-${caller.id}`}
                    checked={allowedCallers.includes(caller.id)}
                    disabled={install.isPending}
                    onCheckedChange={(state) =>
                      setAllowedCallers((current) =>
                        state === true
                          ? [...new Set([...current, caller.id])]
                          : current.filter((one) => one !== caller.id)
                      )
                    }
                  />
                  <Label htmlFor={`install-plugin-caller-${caller.id}`} className="font-normal">
                    {caller.name}
                  </Label>
                </div>
              ))}
            </div>
          </section>
        )}

        <DialogFooter
          submitLabel={
            <>
              <Download className="h-4 w-4" />
              {t("plugins:install.action")}
            </>
          }
          onSubmit={submit}
          pending={install.isPending}
        />
      </DialogContent>
    </Dialog>
  );
}

/** The community's initiatives, ticked one by one. Loaded only once asked for. */
function InitiativePicker({
  picked,
  onChange,
}: {
  picked: number[];
  onChange: (next: number[]) => void;
}) {
  const { t } = useTranslation(["plugins", "common"]);
  const initiatives = useCommunityInitiatives();

  if (initiatives.isLoading) {
    return (
      <SkeletonRegion className="border-l pl-4">
        <SkeletonLines lines={3} />
      </SkeletonRegion>
    );
  }

  return (
    <div className="space-y-2 border-l pl-4">
      {(initiatives.data ?? []).map((initiative) => (
        <div key={initiative.id} className="flex items-center gap-2">
          <Checkbox
            id={`install-plugin-initiative-${initiative.id}`}
            checked={picked.includes(initiative.id)}
            onCheckedChange={(state) =>
              onChange(
                state === true
                  ? [...new Set([...picked, initiative.id])]
                  : picked.filter((one) => one !== initiative.id)
              )
            }
          />
          <Label htmlFor={`install-plugin-initiative-${initiative.id}`} className="font-normal">
            {initiative.name}
          </Label>
        </div>
      ))}
      {picked.length === 0 && (
        <p className="text-muted-foreground text-sm">{t("plugins:placement.none")}</p>
      )}
    </div>
  );
}
