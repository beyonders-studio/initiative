import { IS_APPLE } from "@lexical/utils";
import { RedoIcon, UndoIcon } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { useHistoryActions } from "@/ui/editor/plugins/toolbar/toolbar-actions";

export function HistoryToolbarPlugin() {
  const { undo, redo, canUndo, canRedo } = useHistoryActions();
  const { t } = useTranslation("editor");

  return (
    <div className="flex items-center gap-1">
      <Button
        disabled={!canUndo}
        onClick={undo}
        title={`${t("undo")} (${IS_APPLE ? "⌘Z" : "Ctrl+Z"})`}
        type="button"
        aria-label={t("undo")}
        size="icon-sm"
        variant="ghost"
      >
        <UndoIcon className="size-4" />
      </Button>
      <Button
        disabled={!canRedo}
        onClick={redo}
        title={`${t("redo")} (${IS_APPLE ? "⇧⌘Z" : "Ctrl+Y"})`}
        type="button"
        aria-label={t("redo")}
        size="icon-sm"
        variant="ghost"
      >
        <RedoIcon className="size-4" />
      </Button>
    </div>
  );
}
