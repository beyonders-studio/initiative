import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { type ContentKind, Tool } from "@/api/generated/initiativeAPI.schemas";
import { TagsField } from "@/components/tags/TagsField";
import { type FieldSaveKind, itemSaves, useHeldItem } from "@/hooks/useFieldSave";
import { pluginToolRowSaves } from "@/hooks/usePluginToolRows";
import { useServerForm } from "@/hooks/useServerForm";
import { useSetToolComments } from "@/hooks/useToolComments";
import { type TagHolder, type TagsPatch, tagSaves } from "@/hooks/useToolTags";
import { toast } from "@/lib/mascotToast";
import { toolText } from "@/lib/toolPlugins";
import { isBuiltInTool } from "@/lib/tools";
import { Button } from "@/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/ui/card";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { Switch } from "@/ui/switch";
import { Textarea } from "@/ui/textarea";

import { useToolSettings } from "./ToolSettingsContext";

const ToolTemplateCard = () => {
  const { t } = useTranslation("common");
  const { entity, template } = useToolSettings();
  const [isTemplate, setIsTemplate] = useState(Boolean(entity.is_template));

  const [prevIsTemplate, setPrevIsTemplate] = useState(entity.is_template);
  if (prevIsTemplate !== entity.is_template) {
    setPrevIsTemplate(entity.is_template);
    setIsTemplate(Boolean(entity.is_template));
  }

  if (!template) {
    return null;
  }

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-4">
        <div>
          <CardTitle>{t("toolSettings.template.title")}</CardTitle>
          <CardDescription>{t("toolSettings.template.description")}</CardDescription>
        </div>
        <Switch
          id="tool-settings-template"
          checked={isTemplate}
          onCheckedChange={(value) => {
            // Saved on flip, like the comment switch: the switch shows the new
            // state at once and puts the old one back if the write fails.
            const previous = isTemplate;
            setIsTemplate(value);
            template.mutate({ is_template: value }, { onError: () => setIsTemplate(previous) });
          }}
          disabled={!entity.can.edit || template.isPending}
          aria-label={t("toolSettings.template.toggle")}
        />
      </CardHeader>
    </Card>
  );
};

export const DetailsPage = () => {
  const { t, i18n } = useTranslation("common");
  const { tool, plugin, entity, update, detailsExtra, detailsInline } = useToolSettings();
  // A tool plug-in's description is the text field that describes its rows,
  // named as it names it; one with none has only a name here.
  const describes = plugin ? plugin.description : true;
  const canManage = entity.can.edit;

  // Name and description wait for Save, so a refetch arriving mid-sentence
  // must not take the sentence away.
  const details = useServerForm(
    entity,
    (loaded) => ({
      name: loaded?.name ?? "",
      description: loaded?.description ?? "",
    }),
    entity.id
  );

  // The rest are written the moment they are changed, so the local copy is
  // only the preview and the server stays the truth.
  const [commentsEnabled, setCommentsEnabled] = useState(entity.comments_enabled);

  const [prevEntity, setPrevEntity] = useState(entity);
  if (prevEntity !== entity) {
    setPrevEntity(entity);
    setCommentsEnabled(entity.comments_enabled);
  }

  const tagsSaves: FieldSaveKind<TagHolder, TagsPatch> = isBuiltInTool(tool)
    ? tagSaves[tool as ContentKind]
    : pluginToolRowSaves(tool);
  // What was saved shows until the page reads the tool again.
  const holder = useMemo(() => ({ tags: entity.tags ?? [] }), [entity.tags]);
  const tags = useHeldItem(tagsSaves, entity.id, holder).tags ?? [];
  const setToolComments = useSetToolComments(tool);
  // A wiki's switch governs the threads on its PAGES, which is not what a
  // card labelled with the wiki's name reads as. Held back until it is
  // offered where the pages are.
  const showsCommentSwitch = tool !== Tool.wiki;

  const handleDetailsSave = () => {
    // What is being sent, so anything typed while this is in flight is not
    // counted as saved by it.
    const sent = details.values;
    const trimmedName = sent.name.trim();
    if (!trimmedName) return;
    update?.mutate(
      { name: trimmedName, description: sent.description.trim() || null },
      {
        onSuccess: () => {
          details.settle(sent);
          toast.success(t("toolSettings.detailsUpdated"));
        },
      }
    );
  };

  return (
    <div className="space-y-6">
      {update && (
        <Card>
          <CardContent className="space-y-4 pt-6">
            <Field label={t("name")}>
              <Input
                value={details.values.name}
                onChange={(e) => details.set({ name: e.target.value })}
                placeholder={t("toolSettings.namePlaceholder")}
                disabled={!canManage}
              />
            </Field>
            {describes ? (
              <Field
                label={
                  describes === true ? t("description") : toolText(describes.name, i18n.language)
                }
              >
                <Textarea
                  value={details.values.description}
                  onChange={(e) => details.set({ description: e.target.value })}
                  placeholder={t("toolSettings.descriptionPlaceholder")}
                  disabled={!canManage}
                  rows={3}
                />
              </Field>
            ) : null}
            {canManage && (
              <Button
                onClick={handleDetailsSave}
                disabled={update.isPending || !details.values.name.trim()}
              >
                {update.isPending ? t("toolSettings.saving") : t("save")}
              </Button>
            )}
            {detailsInline && <div className="border-t pt-4 empty:hidden">{detailsInline}</div>}
          </CardContent>
        </Card>
      )}

      {detailsExtra}

      <ToolTemplateCard />

      <Card>
        <CardHeader>
          <CardTitle>{t("toolSettings.tags")}</CardTitle>
          <CardDescription>{t("toolSettings.tagsDescription")}</CardDescription>
        </CardHeader>
        <CardContent>
          {canManage || tags.length ? (
            <TagsField
              id={entity.id}
              label={t("toolSettings.tags")}
              tags={tags}
              saves={itemSaves(tagsSaves, entity.id)}
              readOnly={!canManage}
              initiativeId={entity.initiative_id}
              canOpen={{ tool, id: entity.id }}
              updatedAt={entity.updated_at}
              hideLabel
            />
          ) : (
            <p className="text-muted-foreground text-sm">{t("toolSettings.tagsNoAccess")}</p>
          )}
        </CardContent>
      </Card>

      {showsCommentSwitch && (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between gap-4">
            <div>
              <CardTitle>{t("toolSettings.comments")}</CardTitle>
              <CardDescription>{t("toolSettings.commentsDescription")}</CardDescription>
            </div>
            <Switch
              id="tool-settings-comments-enabled"
              checked={commentsEnabled}
              onCheckedChange={(value) => {
                // Saved on flip rather than behind the Save button above, like
                // the tags: the switch shows the new state immediately and
                // puts the old one back if the write fails.
                const previous = commentsEnabled;
                setCommentsEnabled(value);
                setToolComments.mutate(
                  { id: entity.id, enabled: value },
                  { onError: () => setCommentsEnabled(previous) }
                );
              }}
              disabled={!canManage || setToolComments.isPending}
              aria-label={t("toolSettings.commentsToggle")}
            />
          </CardHeader>
        </Card>
      )}
    </div>
  );
};
