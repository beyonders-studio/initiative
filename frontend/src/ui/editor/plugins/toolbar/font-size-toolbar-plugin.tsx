import { $getSelectionStyleValueForProperty } from "@lexical/selection";
import { $isRangeSelection, type BaseSelection } from "lexical";
import { useState } from "react";

import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { DEFAULT_FONT_SIZE, useApplyFontSize } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { FontSizePicker } from "@/ui/font-size-picker";

export function FontSizeToolbarPlugin() {
  const [fontSize, setFontSize] = useState(DEFAULT_FONT_SIZE);
  const applyFontSize = useApplyFontSize();

  const $updateToolbar = (selection: BaseSelection) => {
    if ($isRangeSelection(selection)) {
      const value = $getSelectionStyleValueForProperty(
        selection,
        "font-size",
        `${DEFAULT_FONT_SIZE}px`
      );
      setFontSize(parseInt(value, 10) || DEFAULT_FONT_SIZE);
    }
  };

  useUpdateToolbarHandler($updateToolbar);

  return <FontSizePicker value={fontSize} onChange={(size) => setFontSize(applyFontSize(size))} />;
}
