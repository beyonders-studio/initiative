/**
 * Copying a tool, with everything inside it, into an initiative, or a row of
 * the whole community into the community.
 *
 * One card for every tool that can be copied, because a copy is one route for
 * every kind (`POST /{tool}/{id}/duplicate`): the server takes the same steps
 * for all of them, and the only choices left are where the copy goes and what
 * it is called.
 */

import { useRouter } from "@tanstack/react-router";
import { Copy } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Tool } from "@/api/generated/initiativeAPI.schemas";
import { useDuplicateTool } from "@/hooks/toolHooks";
import { useHeldSurfaces } from "@/hooks/useCustomRoles";
import { useToolCreateAccess } from "@/hooks/useInitiativeAccess";
import { useInitiative } from "@/hooks/useInitiatives";
import { useCommunityPath } from "@/lib/communityUrl";
import { toast } from "@/lib/mascotToast";
import { toolPluginRowRoute } from "@/lib/toolPlugins";
import { communitySurface, isBuiltInTool, toolDetailRoute } from "@/lib/tools";
import { Button } from "@/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

import { type ToolSettingsEntity, useToolSettings } from "./ToolSettingsContext";

/** Whether this viewer may copy it: write on it, or read on a template, which
 *  is made to be copied. Where the copy may go is the dialog's question. A
 *  notice is published rather than reused, so posts offer no copy here. */
export const canUseDuplicateCard = (tool: string, entity: ToolSettingsEntity): boolean =>
  tool !== Tool.post && (entity.can.edit || Boolean(entity.is_template));

/** The destination for a copy that stays in the community. */
const COMMUNITY = "community";

export const ToolDuplicateCard = () => {
  const { t } = useTranslation("common");
  const router = useRouter();
  const gp = useCommunityPath();
  const { tool, entity } = useToolSettings();
  const { creatableInitiatives: creatable } = useToolCreateAccess(tool);
  // An initiative that keeps its content in is copied only beside itself, so
  // the card waits until it is known whether this one does.
  const source = useInitiative(entity.initiative_id ?? null);
  const keptIn = source.data?.keep_content_in;
  const creatableInitiatives = keptIn
    ? creatable.filter((i) => i.id === entity.initiative_id)
    : creatable;
  // A row of the whole community may be copied beside itself by whoever
  // holds the community's job for its tool.
  const { holds } = useHeldSurfaces();
  const surface = isBuiltInTool(tool) ? communitySurface(tool) : undefined;
  const toCommunity = entity.initiative_id == null && surface !== undefined && holds(surface);
  const here = entity.initiative_id == null ? COMMUNITY : String(entity.initiative_id);

  const [open, setOpen] = useState(false);
  const [initiativeId, setInitiativeId] = useState("");
  const [typedName, setTypedName] = useState<string | null>(null);

  const suggestedName = (id: string) =>
    id === here ? t("toolSettings.duplicate.defaultName", { name: entity.name }) : entity.name;

  const duplicate = useDuplicateTool(tool, {
    onSuccess: (copy) => {
      const initiative = creatableInitiatives.find((i) => i.id === copy.initiative_id);
      toast.success(
        copy.initiative_id == null
          ? t("toolSettings.duplicate.duplicatedCommunity")
          : t("toolSettings.duplicate.duplicated", { initiative: initiative?.name })
      );
      setOpen(false);
      router.navigate({
        to: gp(
          isBuiltInTool(tool)
            ? toolDetailRoute(tool, copy.initiative_id, copy.id)
            : toolPluginRowRoute(copy.initiative_id ?? 0, tool, copy.id)
        ),
      });
    },
  });

  const destinations = [
    ...(toCommunity ? [COMMUNITY] : []),
    ...creatableInitiatives.map((i) => String(i.id)),
  ];
  if (
    !canUseDuplicateCard(tool, entity) ||
    destinations.length === 0 ||
    (entity.initiative_id != null && !source.isSuccess)
  ) {
    return null;
  }

  // The destination chosen, while it is still offered: an initiative that
  // starts keeping its content in with the dialog open takes the choice back
  // to itself.
  const destination = destinations.includes(initiativeId) ? initiativeId : destinations[0];
  // A name typed stays; until then it is the suggestion for the destination.
  const name = typedName ?? suggestedName(destination);

  const openDialog = () => {
    setInitiativeId(destinations.includes(here) ? here : destinations[0]);
    setTypedName(null);
    setOpen(true);
  };

  const submit = () => {
    if (!name.trim()) return;
    duplicate.mutate({
      id: entity.id,
      data:
        destination === COMMUNITY
          ? { name: name.trim() }
          : { name: name.trim(), target_initiative_id: Number(destination) },
    });
  };

  return (
    <>
      <Card>
        <CardHeader>
          <CardTitle>{t("toolSettings.duplicate.title")}</CardTitle>
          <CardDescription>
            {entity.initiative_id == null
              ? t("toolSettings.duplicate.communityDescription")
              : t("toolSettings.duplicate.description")}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Button type="button" variant="outline" onClick={openDialog}>
            <Copy className="h-4 w-4" />
            {t("toolSettings.duplicate.action")}
          </Button>
        </CardContent>
      </Card>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {t("toolSettings.duplicate.dialogTitle", { name: entity.name })}
            </DialogTitle>
            <DialogDescription className="sr-only">
              {t("toolSettings.duplicate.description")}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <Field
              label={
                toCommunity
                  ? t("toolSettings.duplicate.destination")
                  : t("toolSettings.duplicate.initiative")
              }
            >
              <Select value={destination} onValueChange={setInitiativeId}>
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {toCommunity ? (
                    <SelectItem value={COMMUNITY}>
                      {t("toolSettings.duplicate.wholeCommunity")}
                    </SelectItem>
                  ) : null}
                  {creatableInitiatives.map((initiative) => (
                    <SelectItem key={initiative.id} value={String(initiative.id)}>
                      {initiative.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field label={t("name")}>
              <Input
                value={name}
                onChange={(event) => setTypedName(event.target.value)}
                placeholder={t("toolSettings.namePlaceholder")}
                onKeyDown={(event) => {
                  if (event.key === "Enter") submit();
                }}
              />
            </Field>
          </div>
          <DialogFooter
            submitLabel={t("toolSettings.duplicate.action")}
            onSubmit={submit}
            pending={duplicate.isPending}
            pendingLabel={t("toolSettings.duplicate.duplicating")}
            disabled={!name.trim()}
          />
        </DialogContent>
      </Dialog>
    </>
  );
};
