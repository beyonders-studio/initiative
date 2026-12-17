import { $getSelectionStyleValueForProperty } from "@lexical/selection";
import { $isRangeSelection, type BaseSelection } from "lexical";
import { AArrowDownIcon, AArrowUpIcon } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { DEFAULT_FONT_SIZE, useApplyFontSize } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { FONT_SIZES, FontSizePicker } from "@/ui/font-size-picker";
import { RibbonButton } from "@/ui/ribbon";

/** The selection's font size, and Word's buttons to the next size of the list
 *  up and down. */
export function FontSizeToolbarPlugin() {
  const { t } = useTranslation("editor");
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

  const set = (size: number) => setFontSize(applyFontSize(size));
  const steps = [
    ["largerText", AArrowUpIcon, FONT_SIZES.find((size) => size > fontSize)],
    ["smallerText", AArrowDownIcon, FONT_SIZES.filter((size) => size < fontSize).at(-1)],
  ] as const;

  return (
    <>
      <FontSizePicker value={fontSize} onChange={set} bordered />
      {steps.map(([name, Icon, size]) => (
        <RibbonButton
          key={name}
          look="icon"
          icon={<Icon />}
          label={t(name)}
          disabled={size === undefined}
          onClick={() => size !== undefined && set(size)}
        />
      ))}
    </>
  );
}
