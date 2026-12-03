import { $isTableSelection } from "@lexical/table";
import { $isRangeSelection, type BaseSelection, type TextFormatType } from "lexical";
import { useState } from "react";

import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { TEXT_FORMAT_IDS, useTextFormatActions } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { ToggleGroup, ToggleGroupItem } from "@/ui/toggle-group";

export function FontFormatToolbarPlugin() {
  const [activeFormats, setActiveFormats] = useState<string[]>([]);
  const actions = useTextFormatActions(activeFormats);

  const $updateToolbar = (selection: BaseSelection) => {
    if (!($isRangeSelection(selection) || $isTableSelection(selection))) return;

    const formats = TEXT_FORMAT_IDS.filter((format) =>
      selection.hasFormat(format as TextFormatType)
    );
    setActiveFormats((prev) =>
      prev.length === formats.length && formats.every((f) => prev.includes(f)) ? prev : formats
    );
  };

  useUpdateToolbarHandler($updateToolbar);

  return (
    // The toolbar moves between its controls with the arrow keys; the group
    // does not keep a stop of its own.
    <ToggleGroup type="multiple" value={activeFormats} size="sm" rovingFocus={false}>
      {actions.map((action) => (
        <ToggleGroupItem
          key={action.id}
          value={action.id}
          aria-label={action.label}
          title={action.title}
          onClick={action.run}
        >
          {action.icon}
        </ToggleGroupItem>
      ))}
    </ToggleGroup>
  );
}
