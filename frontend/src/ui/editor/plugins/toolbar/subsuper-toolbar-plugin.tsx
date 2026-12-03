import { $isTableSelection } from "@lexical/table";
import { $isRangeSelection, type BaseSelection } from "lexical";
import { useState } from "react";

import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { useSubSuperActions } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { Toggle } from "@/ui/toggle";

export function SubSuperToolbarPlugin() {
  const [active, setActive] = useState("");
  const actions = useSubSuperActions();

  const $updateToolbar = (selection: BaseSelection) => {
    if ($isRangeSelection(selection) || $isTableSelection(selection)) {
      setActive(
        selection.hasFormat("subscript")
          ? "subscript"
          : selection.hasFormat("superscript")
            ? "superscript"
            : ""
      );
    }
  };

  useUpdateToolbarHandler($updateToolbar);

  return actions.map((action) => (
    <Toggle
      key={action.id}
      size="sm"
      pressed={active === action.id}
      aria-label={action.label}
      title={action.label}
      onClick={action.run}
    >
      {action.icon}
    </Toggle>
  ));
}
