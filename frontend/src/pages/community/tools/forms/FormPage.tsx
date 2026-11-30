import { useNavigate, useSearch } from "@tanstack/react-router";
import { ClipboardList, PencilLine } from "lucide-react";
import { useTranslation } from "react-i18next";

import { ContentKind, Tool } from "@/api/generated/initiativeAPI.schemas";
import { ToolCommentsPanel } from "@/components/comments/ToolCommentsPanel";
import { ToolRelationsPanel } from "@/components/entities/ToolRelationsPanel";
import { FormFillIn } from "@/components/tools/forms/FormFillIn";
import { useVersionHistoryMenu } from "@/components/tools/history/VersionHistory";
import { ItemMenu } from "@/components/tools/ItemMenu";
import { ToolAccessStatus } from "@/components/tools/ToolAccessStatus";
import { ToolChest, ToolChestSegment } from "@/components/tools/ToolChest";
import { ToolPageHeader } from "@/components/tools/ToolPageHeader";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useCanonicalInitiativeId } from "@/hooks/useCanonicalInitiativeId";
import { useFormRead, useUpdateForm } from "@/hooks/useForms";
import { useReadOnOpen } from "@/hooks/useNotifications";
import { useRecordOpen } from "@/hooks/usePersonalItems";
import { useRouteId } from "@/hooks/useRouteId";
import { useCommunityPath } from "@/lib/communityUrl";
import { toast } from "@/lib/mascotToast";
import { toolListRoute, toolSettingsRoute } from "@/lib/tools";
import { Button } from "@/ui/button";
import { Card, CardContent } from "@/ui/card";
import { DetailHeaderSkeleton } from "@/ui/page-skeletons";
import { Skeleton } from "@/ui/skeleton";
import { Tabs, TabsBar, TabsContent, TabsTrigger } from "@/ui/tabs";

import { FormBuilder } from "./FormBuilder";
import { FormResponsesTab } from "./FormResponsesTab";
import { FormSummaryTab } from "./FormSummaryTab";
import { FormVersionsTab } from "./FormVersionsTab";

/** The form page's tabs, in order: Fill in for everyone, the rest for
 *  whoever may write the form. */
export const FORM_TABS = ["fill", "responses", "summary", "edit", "versions"] as const;
export type FormTab = (typeof FORM_TABS)[number];

export const isFormTab = (value: unknown): value is FormTab =>
  typeof value === "string" && (FORM_TABS as readonly string[]).includes(value);

/**
 * One form. Everyone who can open it fills it in here and sees their own
 * answers; whoever may write it also reads every response, their summary,
 * builds the questions and publishes them, and keeps its versions. Its
 * links, comments, tags and sharing are every tool's.
 */
export function FormPage() {
  const { t } = useTranslation(["forms", "common"]);
  const formId = useRouteId("formId");
  const communityId = useActiveCommunityId();
  const gp = useCommunityPath();
  const navigate = useNavigate();
  const search = useSearch({ strict: false }) as { tab?: string };
  const formQuery = useFormRead(communityId, formId);
  const form = formQuery.data;
  const initiativeId = useCanonicalInitiativeId(form?.initiative_id);
  useReadOnOpen(Tool.form, form?.id);
  useRecordOpen(Tool.form, form?.id);
  const canEdit = Boolean(form?.can.edit);
  const rename = useUpdateForm(formId ?? 0, {
    onSuccess: () => toast.success(t("details.saved")),
  });
  // A version put back, which its history's sheet says it was.
  const restore = useUpdateForm(formId ?? 0);
  const history = useVersionHistoryMenu({
    kind: ContentKind.form,
    item: form ?? { id: formId ?? 0 },
    canEdit,
    initiativeId: form?.initiative_id ?? null,
    save: (patch) => restore.mutateAsync(patch),
  });

  if (formId === null || formQuery.isError) {
    return (
      <ToolAccessStatus
        error={formQuery.error}
        keys="forms:"
        backTo={gp(toolListRoute(Tool.form, initiativeId))}
        backLabel={t("backToForms")}
        entity={formId === null ? undefined : { kind: "form", id: formId }}
      />
    );
  }

  const tab: FormTab = canEdit && isFormTab(search.tab) ? search.tab : "fill";
  const openTab = (next: string) =>
    void navigate({ to: ".", search: next === "fill" ? {} : { tab: next }, replace: true });

  const fillIn = form ? (
    <Card>
      <CardContent className="py-6">
        {canEdit && form.current_version_id === null ? (
          <div className="space-y-3">
            <p className="text-muted-foreground text-sm">{t("fill.unpublishedWriter")}</p>
            <Button type="button" variant="outline" onClick={() => openTab("edit")}>
              <PencilLine className="h-4 w-4" />
              {t("fill.toBuilder")}
            </Button>
          </div>
        ) : (
          <FormFillIn communityId={communityId} formId={form.id} />
        )}
      </CardContent>
    </Card>
  ) : null;

  return (
    <div className="mx-auto w-full max-w-6xl space-y-6">
      {form ? (
        <ToolPageHeader
          tool={Tool.form}
          initiativeId={form.initiative_id}
          starId={form.id}
          settingsTo={canEdit ? toolSettingsRoute(Tool.form, initiativeId, form.id) : undefined}
          mark={
            <span className="flex size-10 shrink-0 items-center justify-center rounded-lg border bg-muted text-muted-foreground">
              <ClipboardList className="size-5" aria-hidden />
            </span>
          }
          chest={
            <ToolChest tool={Tool.form} entity={form}>
              <ToolChestSegment label={t("chest.version")}>
                {form.current_version_number === null
                  ? t("card.unpublished")
                  : t("versions.name", { number: form.current_version_number })}
              </ToolChestSegment>
              {canEdit ? (
                <ToolChestSegment label={t("chest.responses")}>
                  <span className="tabular-nums">{form.response_count}</span>
                </ToolChestSegment>
              ) : null}
            </ToolChest>
          }
          title={form.name}
          onRename={canEdit ? (name) => rename.mutateAsync({ name }) : undefined}
          titleExtras={<ItemMenu>{history.item}</ItemMenu>}
        >
          {form.description ? (
            <p className="max-w-prose whitespace-pre-line text-muted-foreground">
              {form.description}
            </p>
          ) : null}
        </ToolPageHeader>
      ) : (
        <DetailHeaderSkeleton actions={0} description={false} />
      )}

      {!form ? (
        <Skeleton className="h-64 w-full" />
      ) : canEdit ? (
        <Tabs value={tab} onValueChange={openTab} className="space-y-4">
          <TabsBar>
            {FORM_TABS.map((each) => (
              <TabsTrigger key={each} value={each}>
                {t(`tabs.${each}`)}
              </TabsTrigger>
            ))}
          </TabsBar>
          <TabsContent value="fill">{fillIn}</TabsContent>
          <TabsContent value="responses">
            <FormResponsesTab communityId={communityId} form={form} />
          </TabsContent>
          <TabsContent value="summary">
            <FormSummaryTab communityId={communityId} form={form} />
          </TabsContent>
          <TabsContent value="edit">
            <FormBuilder communityId={communityId} form={form} />
          </TabsContent>
          <TabsContent value="versions">
            <FormVersionsTab communityId={communityId} form={form} onEdit={() => openTab("edit")} />
          </TabsContent>
        </Tabs>
      ) : (
        fillIn
      )}

      <ToolRelationsPanel
        tool={Tool.form}
        entity={form}
        canEdit={canEdit}
        entityTitle={form?.name}
      />
      {form ? <ToolCommentsPanel tool={Tool.form} entity={form} /> : null}
      {history.sheet}
    </div>
  );
}
