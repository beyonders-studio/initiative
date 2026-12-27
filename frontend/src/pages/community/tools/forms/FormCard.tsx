import { ClipboardList } from "lucide-react";
import { useTranslation } from "react-i18next";

import { type FormSummary, Tool } from "@/api/generated/initiativeAPI.schemas";
import { RowFolderPath } from "@/components/tools/folders/FolderPath";
import { ToolCard } from "@/components/tools/ToolCard";
import { isAnswered } from "@/lib/forms";
import { toolDetailRoute } from "@/lib/tools";
import { Badge } from "@/ui/badge";

/**
 * One form in a list of them: its name and introduction, and where it has
 * got to. For the reader who fills it in, whether they have; for a writer,
 * how many have answered.
 */
export const FormCard = ({ form }: { form: FormSummary }) => {
  const { t } = useTranslation("forms");

  return (
    <ToolCard
      to={toolDetailRoute(Tool.form, form.initiative_id, form.id)}
      name={form.name}
      description={form.description}
      tags={form.tags}
      folder={
        <RowFolderPath
          tool={Tool.form}
          initiativeId={form.initiative_id}
          folderId={form.folder_id}
        />
      }
      mark={
        <span className="mt-0.5 flex size-10 shrink-0 items-center justify-center rounded-lg border bg-muted text-muted-foreground transition group-hover:text-foreground">
          <ClipboardList className="size-5" aria-hidden />
        </span>
      }
    >
      <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
        {form.current_version_id === null ? (
          <Badge variant="outline">{t("card.unpublished")}</Badge>
        ) : form.can.edit ? (
          <Badge variant="secondary">{t("card.responses", { count: form.response_count })}</Badge>
        ) : isAnswered(form.my_response) ? (
          <Badge variant="secondary">{t("card.answered")}</Badge>
        ) : (
          <Badge variant="outline">{t("card.toAnswer")}</Badge>
        )}
      </div>
    </ToolCard>
  );
};
