import { Archive, Pencil, Tags, Trash2 } from "lucide-react";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { TaskListRead } from "@/api/generated/initiativeAPI.schemas";
import { Button } from "@/ui/button";
import { ContextMenuContent } from "@/ui/context-menu";
import { DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator } from "@/ui/dropdown-menu";
import { SelectionBar } from "@/ui/selection-bar";

import { type ExportParams, ExportTasksButton } from "./ExportTasksButton";

export type TaskSelectionActions = {
  selectedTasks: TaskListRead[];
  onEdit: () => void;
  onEditTags: () => void;
  onArchive: () => void;
  onDelete: () => void;
  isArchiving?: boolean;
};

/** What can be done to the selected tasks, the same in the bar above them
 *  and in the menu a right click on one of them opens. */
const useSelectionActions = ({
  onEdit,
  onEditTags,
  onArchive,
  onDelete,
  isArchiving,
}: TaskSelectionActions) => {
  const { t } = useTranslation(["tasks", "common"]);
  return [
    { key: "tags", icon: <Tags />, label: t("bulkEdit.editTags"), run: onEditTags },
    { key: "edit", icon: <Pencil />, label: t("common:edit"), run: onEdit },
    {
      key: "archive",
      icon: <Archive />,
      label: isArchiving ? t("edit.archiving") : t("edit.archive"),
      run: onArchive,
      busy: isArchiving,
    },
    { key: "delete", icon: <Trash2 />, label: t("common:delete"), run: onDelete },
  ];
};

export const TaskBulkEditPanel = ({
  exportParams,
  ...selection
}: TaskSelectionActions & {
  /** When set, an "Export Selected" action renders ahead of the edit
   * actions, exporting exactly this selector (an ``id in_`` condition). */
  exportParams?: ExportParams;
}) => {
  const { t } = useTranslation(["tasks", "exports"]);
  const actions = useSelectionActions(selection);
  return (
    <SelectionBar label={t("bulkEdit.selected", { count: selection.selectedTasks.length })}>
      {exportParams && (
        <ExportTasksButton params={exportParams} label={t("exports:export.selected")} />
      )}
      {actions.map(({ key, icon, label, run, busy }) => (
        <Button
          key={key}
          variant={key === "delete" ? "destructive" : "outline"}
          size="sm"
          onClick={run}
          disabled={busy}
        >
          {icon}
          {label}
        </Button>
      ))}
    </SelectionBar>
  );
};

/** The menu a right click on a selected task opens: the bar's actions, for
 *  every task selected, its export first and Archive and Delete last. */
export const TaskSelectionMenu = ({
  exporting,
  ...selection
}: TaskSelectionActions & {
  /** The selection's export (`useExportSelectedEntry`), which the page holds. */
  exporting?: ReactNode;
}) => {
  const { t } = useTranslation("tasks");
  const [tags, edit, ...last] = useSelectionActions(selection);
  return (
    <ContextMenuContent>
      <DropdownMenuLabel>
        {t("bulkEdit.selected", { count: selection.selectedTasks.length })}
      </DropdownMenuLabel>
      {exporting}
      {[tags, edit].map(({ key, icon, label, run }) => (
        <DropdownMenuItem key={key} onSelect={run}>
          {icon}
          {label}
        </DropdownMenuItem>
      ))}
      <DropdownMenuSeparator />
      {last.map(({ key, icon, label, run, busy }) => (
        <DropdownMenuItem key={key} className="text-destructive" disabled={busy} onSelect={run}>
          {icon}
          {label}
        </DropdownMenuItem>
      ))}
    </ContextMenuContent>
  );
};
