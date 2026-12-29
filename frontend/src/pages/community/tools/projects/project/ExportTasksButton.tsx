import { FileDown } from "lucide-react";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { ExportTasksParams } from "@/api/generated/initiativeAPI.schemas";
import {
  ExportButton,
  type ExportFormatOption,
  useExportFormat,
} from "@/components/exports/ExportButton";
import {
  DropdownMenuItem,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
} from "@/ui/dropdown-menu";

export type ExportParams = Pick<
  ExportTasksParams,
  | "conditions"
  | "sort"
  | "tz"
  | "include_archived"
  | "group_by"
  | "bucket"
  | "hidden_groups"
  | "columns"
  | "detail"
>;

interface ExportTasksButtonProps {
  /** The selector for the snapshot — the current list filters, or an
   * ``id in_`` condition for an explicit selection. */
  params: ExportParams;
  /** Idle-state label override (e.g. "Export Selected"). */
  label?: string;
  /** See ExportButton: exactly one instance per view adopts pending jobs. */
  resumePending?: boolean;
}

const TASK_FORMATS: ExportFormatOption[] = [
  { format: "pdf", labelKey: "export.formatPdf" },
  // One task per page with description, checklist and comments (PDF only).
  { format: "pdf", labelKey: "export.formatPdfDetailed", extraParams: { layout: "detailed" } },
  { format: "csv", labelKey: "export.formatCsv" },
  { format: "xlsx", labelKey: "export.formatXlsx" },
  { format: "md", labelKey: "export.formatMd" },
  { format: "md", labelKey: "export.formatMdChecklist", extraParams: { layout: "checklist" } },
];

export function ExportTasksButton({ params, label, resumePending }: ExportTasksButtonProps) {
  return (
    <ExportButton
      endpoint="/exports/tasks"
      params={params}
      formats={TASK_FORMATS}
      filenameStem="tasks"
      label={label}
      resumePending={resumePending}
    />
  );
}

/**
 * Export Selected, as a menu's entry: each format downloads at once. The page
 * calls it, so an export that takes a while outlives the menu. Nothing
 * without `params`.
 */
export function useExportSelectedEntry(params: ExportParams | undefined): ReactNode {
  const { t } = useTranslation("exports");
  const { busy, exportAs } = useExportFormat({
    endpoint: "/exports/tasks",
    params: params ?? {},
    filenameStem: "tasks",
  });
  if (!params) return null;
  return (
    <DropdownMenuSub>
      <DropdownMenuSubTrigger disabled={busy}>
        <FileDown />
        {t("export.selected")}
      </DropdownMenuSubTrigger>
      <DropdownMenuSubContent>
        {TASK_FORMATS.map((option) => (
          <DropdownMenuItem key={option.labelKey} onSelect={() => void exportAs(option)}>
            {t(option.labelKey as never)}
          </DropdownMenuItem>
        ))}
      </DropdownMenuSubContent>
    </DropdownMenuSub>
  );
}
