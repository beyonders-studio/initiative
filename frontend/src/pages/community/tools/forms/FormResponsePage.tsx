import { Archive, ArchiveRestore, Pencil, Undo2 } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  ContentKind,
  type FormResponseRead,
  SearchEntityType,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { ToolRelationsPanel } from "@/components/entities/ToolRelationsPanel";
import { TagsField } from "@/components/tags/TagsField";
import { FormAnswers } from "@/components/tools/forms/FormAnswers";
import { FormResponseEditor } from "@/components/tools/forms/FormFillIn";
import { Person, ResponseState } from "@/components/tools/forms/responseParts";
import { ToolAccessStatus } from "@/components/tools/ToolAccessStatus";
import { ToolPageHeader } from "@/components/tools/ToolPageHeader";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useArchiveEntity, useUnarchiveEntity } from "@/hooks/useArchive";
import { useAuth } from "@/hooks/useAuth";
import { useCanonicalInitiativeId } from "@/hooks/useCanonicalInitiativeId";
import { itemSaves, useItemFieldSave, useShownWithPending } from "@/hooks/useFieldSave";
import {
  formResponseSaves,
  useFormRead,
  useFormResponse,
  useFormVersion,
  useReopenFormResponse,
} from "@/hooks/useForms";
import { propertySaves } from "@/hooks/useProperties";
import { usePropertyEnv } from "@/hooks/usePropertyEnv";
import { useRouteId } from "@/hooks/useRouteId";
import { useCommunityPath } from "@/lib/communityUrl";
import { toast } from "@/lib/mascotToast";
import { toolDetailRoute } from "@/lib/tools";
import { Button } from "@/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/ui/card";
import { PropertiesField } from "@/ui/layouts/fieldEditors";
import { dateTimeFormat } from "@/ui/lib/intl";
import { DetailHeaderSkeleton } from "@/ui/page-skeletons";
import { Skeleton } from "@/ui/skeleton";

/** A response's tags: its form's writers pick them as any item's are, and a
 *  reader sees those it has. */
const ResponseTags = ({
  formId,
  response,
  canWrite,
}: {
  formId: number;
  response: FormResponseRead;
  canWrite: boolean;
}) => {
  const { t } = useTranslation(["forms", "tags"]);
  const label = t("response.tags");
  const save = useItemFieldSave(formResponseSaves(formId), response.id, label);
  const tags = response.tags ?? [];
  if (!canWrite && tags.length === 0) return null;
  return (
    <Card>
      <CardContent className="py-6">
        <TagsField
          label={label}
          tags={tags}
          save={save}
          readOnly={!canWrite}
          placeholder={t("tags:picker.defaultPlaceholder")}
        />
      </CardContent>
    </Card>
  );
};

/**
 * One response: its answers under the wording of the version it answered,
 * who gave them, and the work linked to it. Its respondent edits it while
 * the form allows; the form's writers send a submitted one back to be
 * corrected, seal one by archiving it, tag it, and keep the initiative's
 * properties on it.
 */
export function FormResponsePage() {
  const { t, i18n } = useTranslation(["forms", "common", "properties"]);
  const formId = useRouteId("formId");
  const responseId = useRouteId("responseId");
  const communityId = useActiveCommunityId();
  const gp = useCommunityPath();
  const { user } = useAuth();
  const form = useFormRead(communityId, formId).data;
  // Its tags show as they are picked, before the server answers.
  const responseQuery = useShownWithPending(
    formResponseSaves(formId ?? 0),
    responseId,
    useFormResponse(communityId, formId ?? 0, responseId)
  );
  const response = responseQuery.data;
  const version = useFormVersion(communityId, formId ?? 0, response?.form_version_id).data;
  const initiativeId = useCanonicalInitiativeId(form?.initiative_id);
  const [editing, setEditing] = useState(false);
  const canWrite = Boolean(form?.can.edit);
  const propertyEnv = usePropertyEnv({
    initiativeId: form?.initiative_id ?? null,
    enabled: canWrite && form?.initiative_id != null,
  });
  const reopen = useReopenFormResponse(communityId, formId ?? 0, {
    onSuccess: () => toast.success(t("response.reopened")),
  });
  const archive = useArchiveEntity({ onSuccess: () => toast.success(t("response.archived")) });
  const unarchive = useUnarchiveEntity({
    onSuccess: () => toast.success(t("response.unarchived")),
  });

  const formRoute = formId === null ? null : toolDetailRoute(Tool.form, initiativeId, formId);
  if (formId === null || responseId === null || responseQuery.isError) {
    return (
      <ToolAccessStatus
        error={responseQuery.error}
        keys="forms:response."
        backTo={gp(formRoute ?? "/")}
        backLabel={t("response.backToForm")}
        entity={
          responseId === null ? undefined : { kind: SearchEntityType.form_response, id: responseId }
        }
      />
    );
  }

  const archived = response?.archived_at != null;
  const open = !archived && form?.archived_at == null;
  const mayEdit =
    open &&
    response?.respondent_id === user?.id &&
    (response?.submitted_at == null || Boolean(form?.edit_after_submit));
  const target = { entityType: ContentKind.form_response, entityId: responseId };
  const when = dateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" });

  return (
    <div className="mx-auto w-full max-w-4xl space-y-6">
      {form && response ? (
        <ToolPageHeader
          tool={Tool.form}
          initiativeId={form.initiative_id}
          trail={formRoute ? [{ label: form.name, to: formRoute }] : undefined}
          title={t("response.title", { name: form.name })}
          titleExtras={
            <div className="flex flex-wrap gap-2">
              {mayEdit && !editing ? (
                <Button type="button" variant="outline" size="sm" onClick={() => setEditing(true)}>
                  <Pencil className="h-4 w-4" />
                  {t("fill.edit")}
                </Button>
              ) : null}
              {canWrite && open && response.submitted_at ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={reopen.isPending}
                  onClick={() => reopen.mutate(response.id)}
                >
                  <Undo2 className="h-4 w-4" />
                  {t("response.reopen")}
                </Button>
              ) : null}
              {canWrite ? (
                archived ? (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={unarchive.isPending}
                    onClick={() => unarchive.mutate(target)}
                  >
                    <ArchiveRestore className="h-4 w-4" />
                    {t("response.unarchive")}
                  </Button>
                ) : (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={archive.isPending}
                    onClick={() => archive.mutate(target)}
                  >
                    <Archive className="h-4 w-4" />
                    {t("response.archive")}
                  </Button>
                )
              ) : null}
            </div>
          }
        >
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-muted-foreground text-sm">
            <Person userId={response.respondent_id} variant="chip" />
            <span>{t("versions.name", { number: response.version_number ?? "" })}</span>
            <ResponseState response={response} />
            {response.submitted_at ? (
              <span>
                {t("response.submittedOn", { date: when.format(new Date(response.submitted_at)) })}
              </span>
            ) : null}
          </div>
        </ToolPageHeader>
      ) : (
        <DetailHeaderSkeleton actions={0} description={false} />
      )}

      <Card>
        <CardContent className="py-6">
          {!form || !response || !version ? (
            <Skeleton className="h-40 w-full" />
          ) : editing && mayEdit ? (
            <FormResponseEditor
              communityId={communityId}
              form={form}
              version={version}
              response={response}
              onCancel={() => setEditing(false)}
              onSaved={() => setEditing(false)}
            />
          ) : (
            <FormAnswers
              sections={version.sections}
              answers={response.answers}
              updatedAt={response.updated_at}
            />
          )}
        </CardContent>
      </Card>

      {form && response ? (
        <ResponseTags formId={form.id} response={response} canWrite={canWrite && !archived} />
      ) : null}

      {form &&
      response &&
      form.initiative_id !== null &&
      (canWrite || response.properties?.length) ? (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t("properties:title")}</CardTitle>
          </CardHeader>
          <CardContent>
            <PropertiesField
              saves={itemSaves(propertySaves[ContentKind.form_response], response.id)}
              env={propertyEnv}
              id={response.id}
              properties={response.properties ?? []}
              readOnly={!canWrite || archived}
              initiativeId={form.initiative_id}
              updatedAt={response.updated_at}
              hideLabel
            />
          </CardContent>
        </Card>
      ) : null}

      <ToolRelationsPanel
        tool={Tool.form}
        entity={form}
        target={{ type: SearchEntityType.form_response, id: responseId }}
        canEdit={canWrite}
        entityTitle={form ? t("response.title", { name: form.name }) : undefined}
      />
    </div>
  );
}
