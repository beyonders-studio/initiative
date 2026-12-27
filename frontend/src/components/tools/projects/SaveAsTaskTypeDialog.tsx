/**
 * Saving a task as a task type of its project: the type takes the task's own
 * type's look and page, and starts new tasks with what this one holds. The
 * task stays as it is.
 */
import { type FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import { useCreateTaskType } from "@/hooks/useProjects";
import { useTask } from "@/hooks/useTasks";
import { toast } from "@/lib/mascotToast";
import type { ProjectTask } from "@/lib/partOfProject";
import { startingValuesFrom } from "@/lib/taskTypeStart";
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
import { StatusMessage } from "@/ui/status-message";

/** The server's limits (`schemas/tenant/task_type.py`). */
const MAX_NAME = 100;
const MAX_CHECKLIST = 50;

interface SaveAsTaskTypeDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  task: ProjectTask;
}

export const SaveAsTaskTypeDialog = ({ open, onOpenChange, task }: SaveAsTaskTypeDialogProps) => (
  <Dialog open={open} onOpenChange={onOpenChange}>
    <DialogContent>
      <SaveAsTaskTypeForm task={task} onSaved={() => onOpenChange(false)} />
    </DialogContent>
  </Dialog>
);

// Drawn only while the dialog is open, so the whole task is read only then: a
// list's row has no description or checklist lines.
const SaveAsTaskTypeForm = ({ task, onSaved }: { task: ProjectTask; onSaved: () => void }) => {
  const { t } = useTranslation(["tasks", "projects"]);
  const [name, setName] = useState(task.title.slice(0, MAX_NAME));
  const { data: full, isError } = useTask(task.id);
  const createType = useCreateTaskType(task.project_id, {
    onSuccess: (created) => {
      onSaved();
      toast.success(t("saveAsType.saved", { name: created.name }));
    },
  });
  const tooLong = (full?.checklist?.length ?? 0) > MAX_CHECKLIST;

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!full || !name.trim() || tooLong) return;
    createType.mutate({
      name: name.trim(),
      start_from_type_id: full.task_type_id,
      starting_values: startingValuesFrom(full),
    });
  };

  return (
    <form onSubmit={handleSubmit} className="contents">
      <DialogHeader>
        <DialogTitle>{t("saveAsType.action")}</DialogTitle>
        <DialogDescription>{t("saveAsType.description")}</DialogDescription>
      </DialogHeader>
      {isError ? (
        <StatusMessage />
      ) : (
        <Field
          label={t("projects:taskTypes.nameLabel")}
          error={tooLong && t("saveAsType.checklistTooLong", { max: MAX_CHECKLIST })}
        >
          <Input
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={MAX_NAME}
          />
        </Field>
      )}
      <DialogFooter
        submitLabel={t("saveAsType.submit")}
        pending={createType.isPending}
        disabled={!full || !name.trim() || tooLong}
      />
    </form>
  );
};
