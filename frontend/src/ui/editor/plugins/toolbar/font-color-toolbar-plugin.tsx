import { $getSelectionStyleValueForProperty, $patchStyleText } from "@lexical/selection";
import { $getSelection, $isRangeSelection, $setSelection, type RangeSelection } from "lexical";
import { BaselineIcon, HighlighterIcon } from "lucide-react";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { ColorTrigger } from "@/ui/cell-format-controls";
import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { colorOfStyle, colorStyle } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { $editFormatting } from "@/ui/editor/suggestions/suggestions-extension";

/** The text's color, or with `highlight` the color behind it. */
export function FontColorToolbarPlugin({ highlight = false }: { highlight?: boolean }) {
  const { t } = useTranslation("editor");
  const { activeEditor } = useToolbarContext();
  const property = highlight ? "background-color" : "color";

  const [color, setColor] = useState("");
  const saved = useRef<RangeSelection | null>(null);

  useUpdateToolbarHandler((selection) => {
    if ($isRangeSelection(selection)) {
      setColor(colorOfStyle($getSelectionStyleValueForProperty(selection, property, "")));
    }
  });

  return (
    <ColorTrigger
      icon={
        highlight ? <HighlighterIcon className="size-4" /> : <BaselineIcon className="size-4" />
      }
      label={t(highlight ? "background" : "textColor")}
      look="icon"
      value={color}
      active={Boolean(color)}
      alpha={highlight}
      onOpenChange={(open) => {
        // The color lands on the text that was selected when the picker
        // opened, and the writer goes back to it once it closes.
        if (open) {
          saved.current = activeEditor.getEditorState().read(() => {
            const selection = $getSelection();
            return $isRangeSelection(selection) ? selection.clone() : null;
          });
        } else {
          activeEditor.focus();
        }
      }}
      onPick={(picked) => {
        const selection = saved.current;
        if (!selection) return;
        activeEditor.update(() => {
          $setSelection(selection.clone());
          const restored = $getSelection();
          if (restored) {
            $editFormatting(() =>
              $patchStyleText(restored, { [property]: colorStyle(picked, highlight) || null })
            );
          }
        });
      }}
    />
  );
}
