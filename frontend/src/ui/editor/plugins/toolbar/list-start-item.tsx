import { UPDATE_LIST_START_COMMAND } from "@lexical/list";
import { type FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { DialogFooter } from "@/ui/dialog";
import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { $selectedList } from "@/ui/editor/extensions/list-extension";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";

/** The highest number a list starts at, as in Word and in the exports. */
const LIST_START_MAX = 32_767;

function ListStartDialog({
  initial,
  onApply,
}: {
  initial: number;
  onApply: (start: number) => void;
}) {
  const { t } = useTranslation("editor");
  const [typed, setTyped] = useState(String(initial));
  const start = Number(typed);
  const valid =
    typed.trim() !== "" && Number.isInteger(start) && start >= 0 && start <= LIST_START_MAX;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (valid) onApply(start);
  };

  return (
    <form onSubmit={submit}>
      <Field label={t("listStart.number")}>
        <Input
          type="number"
          inputMode="numeric"
          min={0}
          max={LIST_START_MAX}
          step={1}
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
        />
      </Field>
      <DialogFooter className="mt-4">
        <Button type="submit" disabled={!valid}>
          {t("listStart.apply")}
        </Button>
      </DialogFooter>
    </form>
  );
}

/** Word's Set Numbering Value: the number the list the caret is in starts at. */
export function ListStartItem() {
  const { t } = useTranslation("editor");
  const { activeEditor, showModal } = useToolbarContext();

  const ask = () => {
    const list = activeEditor.read(() => {
      const selected = $selectedList();
      return selected && { key: selected.getKey(), start: selected.getStart() };
    });
    if (!list) return;
    showModal(t("listStart.title"), (onClose) => (
      <ListStartDialog
        initial={list.start}
        onApply={(newStart) => {
          activeEditor.dispatchCommand(UPDATE_LIST_START_COMMAND, {
            listNodeKey: list.key,
            newStart,
          });
          onClose();
        }}
      />
    ));
  };

  return <DropdownMenuItem onSelect={ask}>{t("listStart.label")}</DropdownMenuItem>;
}
