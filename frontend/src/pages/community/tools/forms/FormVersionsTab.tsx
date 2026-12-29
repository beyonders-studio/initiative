import { Eye, PencilLine } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { FormRead, FormVersionSummary } from "@/api/generated/initiativeAPI.schemas";
import { Person } from "@/components/tools/forms/responseParts";
import { useFormVersion, useFormVersions, useStartFormDraft } from "@/hooks/useForms";
import { questionDefinition } from "@/lib/forms";
import { toast } from "@/lib/mascotToast";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { Card, CardContent } from "@/ui/card";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ContextMenuArea, ContextMenuContent } from "@/ui/context-menu";
import { Dialog, DialogBody, DialogContent, DialogHeader, DialogTitle } from "@/ui/dialog";
import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { dateTimeFormat } from "@/ui/lib/intl";
import { iconForPropertyType } from "@/ui/properties/propertyTypeIcons";
import { Skeleton } from "@/ui/skeleton";
import { StatusMessage } from "@/ui/status-message";

/** One version's questions as they were asked: each section, and each
 *  question's wording, kind of answer, options, help and whether it was
 *  required. */
const VersionQuestions = ({ form, versionId }: { form: FormRead; versionId: number }) => {
  const { t } = useTranslation(["forms", "properties"]);
  const version = useFormVersion(form.id, versionId);
  if (version.isError) return <StatusMessage onRetry={() => void version.refetch()} />;
  if (!version.data) return <Skeleton className="h-40 w-full" />;
  const questions = new Map(
    version.data.sections.flatMap((section) => section.questions).map((q) => [q.key, q])
  );

  return (
    <div className="space-y-6">
      {version.data.sections.map((section) => (
        <section key={section.key} className="space-y-3">
          {section.title ? <h3 className="font-semibold">{section.title}</h3> : null}
          {section.description ? (
            <p className="whitespace-pre-line text-muted-foreground text-sm">
              {section.description}
            </p>
          ) : null}
          {section.show_when ? (
            <p className="text-muted-foreground text-xs">
              {t("versions.shownWhen", {
                question: questions.get(section.show_when.question)?.definition.name ?? "",
              })}
            </p>
          ) : null}
          <ol className="space-y-3">
            {section.questions.map((question) => {
              const definition = questionDefinition(question.definition);
              const Icon = iconForPropertyType(definition.type);
              return (
                <li key={question.key} className="space-y-1 rounded-md border p-3">
                  <div className="flex items-start justify-between gap-2">
                    <span className="font-medium text-sm">{definition.name}</span>
                    {question.required ? (
                      <span className="text-muted-foreground text-xs">{t("fill.required")}</span>
                    ) : null}
                  </div>
                  <p className="flex items-center gap-1.5 text-muted-foreground text-xs">
                    <Icon className="h-3.5 w-3.5" aria-hidden />
                    {t(`properties:types.${definition.type}`)}
                  </p>
                  {definition.options?.length ? (
                    <ul className="flex flex-wrap gap-1 pt-1">
                      {definition.options.map((option) => (
                        <li key={option.value}>
                          <Badge variant="outline">{option.label}</Badge>
                        </li>
                      ))}
                    </ul>
                  ) : null}
                  {question.help ? (
                    <p className="whitespace-pre-line text-muted-foreground text-sm">
                      {question.help}
                    </p>
                  ) : null}
                </li>
              );
            })}
          </ol>
        </section>
      ))}
    </div>
  );
};

/**
 * The Versions tab, for a writer: every published version, newest first,
 * with who published it, when, and how many answered it. Any one opens as it
 * was asked, and Edit from this version starts the draft from it.
 */
export const FormVersionsTab = ({
  form,
  onEdit,
}: {
  form: FormRead;
  /** Takes the writer to the builder, once the draft is started. */
  onEdit: () => void;
}) => {
  const { t, i18n } = useTranslation("forms");
  const versions = useFormVersions(form.id);
  const [opened, setOpened] = useState<FormVersionSummary | null>(null);
  // Starting from a version replaces the draft, so a draft asks first.
  const [replacing, setReplacing] = useState<FormVersionSummary | null>(null);
  const startDraft = useStartFormDraft(form.id, {
    onSuccess: () => {
      setReplacing(null);
      toast.success(t("versions.editFromDone"));
      onEdit();
    },
  });
  const editFrom = (version: FormVersionSummary) =>
    form.draft_version_id === null ? startDraft.mutate(version.id) : setReplacing(version);

  if (versions.isError) return <StatusMessage onRetry={() => void versions.refetch()} />;
  if (!versions.data) return <Skeleton className="h-40 w-full" />;
  const published = versions.data.items.filter((version) => version.version_number != null);
  const when = dateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" });

  return (
    <div className="space-y-4">
      {form.draft_version_id !== null ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-dashed p-3">
          <p className="text-sm">{t("versions.draft")}</p>
          <Button type="button" variant="outline" size="sm" onClick={onEdit}>
            <PencilLine className="h-4 w-4" />
            {t("versions.openDraft")}
          </Button>
        </div>
      ) : null}
      {published.length === 0 ? (
        <p className="text-muted-foreground text-sm">{t("versions.empty")}</p>
      ) : (
        // A right click on a version offers what its buttons do.
        <ContextMenuArea
          menu={(id) => {
            const version = published.find((each) => String(each.id) === id);
            return version ? (
              <ContextMenuContent>
                <DropdownMenuItem onSelect={() => setOpened(version)}>
                  <Eye />
                  {t("versions.open")}
                </DropdownMenuItem>
                <DropdownMenuItem
                  disabled={startDraft.isPending}
                  onSelect={() => editFrom(version)}
                >
                  <PencilLine />
                  {t("versions.editFrom")}
                </DropdownMenuItem>
              </ContextMenuContent>
            ) : null;
          }}
        >
          <ul className="space-y-3">
            {published.map((version) => (
              <li key={version.id} data-menu-item={version.id}>
                <Card>
                  <CardContent className="flex flex-wrap items-center justify-between gap-3 py-4">
                    <div className="min-w-0 space-y-1">
                      <p className="flex flex-wrap items-center gap-2 font-medium">
                        {t("versions.name", { number: version.version_number })}
                        {version.id === form.current_version_id ? (
                          <Badge variant="secondary">{t("versions.current")}</Badge>
                        ) : null}
                        {(version.version_number ?? 0) < form.counts_from_version ? (
                          <Badge variant="outline">{t("states.stale")}</Badge>
                        ) : null}
                      </p>
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-muted-foreground text-sm">
                        <Person userId={version.published_by} variant="chip" />
                        <span>
                          {version.published_at ? when.format(new Date(version.published_at)) : ""}
                        </span>
                        <span aria-hidden>·</span>
                        <span>
                          {t("versions.responses", { count: version.response_count ?? 0 })}
                        </span>
                      </div>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => setOpened(version)}
                      >
                        <Eye className="h-4 w-4" />
                        {t("versions.open")}
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={startDraft.isPending}
                        onClick={() => editFrom(version)}
                      >
                        <PencilLine className="h-4 w-4" />
                        {t("versions.editFrom")}
                      </Button>
                    </div>
                  </CardContent>
                </Card>
              </li>
            ))}
          </ul>
        </ContextMenuArea>
      )}

      <ConfirmDialog
        open={replacing !== null}
        onOpenChange={(open) => !open && setReplacing(null)}
        title={t("versions.replaceTitle", { number: replacing?.version_number ?? "" })}
        description={t("versions.replaceDescription")}
        confirmLabel={t("versions.editFrom")}
        isLoading={startDraft.isPending}
        onConfirm={() => replacing && startDraft.mutate(replacing.id)}
      />

      <Dialog open={opened !== null} onOpenChange={(open) => !open && setOpened(null)}>
        <DialogContent className="sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>
              {t("versions.name", { number: opened?.version_number ?? "" })}
            </DialogTitle>
          </DialogHeader>
          <DialogBody>
            {opened ? <VersionQuestions form={form} versionId={opened.id} /> : null}
          </DialogBody>
        </DialogContent>
      </Dialog>
    </div>
  );
};
