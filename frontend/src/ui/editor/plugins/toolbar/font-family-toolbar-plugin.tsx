import { $getSelectionStyleValueForProperty } from "@lexical/selection";
import { $isRangeSelection, type BaseSelection } from "lexical";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { cellBrandRole } from "@/ui/cell-format";
import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { useApplyStyle } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { FontMenu } from "@/ui/font-menu";
import { brandRoleOf, DEFAULT_FONT_NAME, fontFamily, fontName } from "@/ui/fonts";
import { brandFamily } from "@/ui/host";
import { useFileTheme } from "@/ui/theme";

/** Where text that names no font is set in the Heading font, not the Body. */
const HEADINGS = new Set(["title", "h1", "h2", "h3", "h4", "h5", "h6"]);

/** The font the selection is set in, and the fonts it can be set in. Text that
 *  names none is in its theme's: Heading in a title or heading, Body
 *  elsewhere. */
export function FontFamilyToolbarPlugin() {
  const { t } = useTranslation("editor");
  const fileTheme = useFileTheme();
  const { blockType } = useToolbarContext();
  const applyStyle = useApplyStyle();
  const [family, setFamily] = useState("");

  const $updateToolbar = (selection: BaseSelection) => {
    if ($isRangeSelection(selection)) {
      setFamily($getSelectionStyleValueForProperty(selection, "font-family", ""));
    }
  };

  useUpdateToolbarHandler($updateToolbar);

  const role =
    brandRoleOf(family) ??
    (!family && fileTheme ? (HEADINGS.has(blockType) ? "heading" : "body") : undefined);

  return (
    <FontMenu
      value={role ? `brand:${role}` : fontName(family) || DEFAULT_FONT_NAME}
      label={t("font")}
      onChange={(value) => {
        const picked = cellBrandRole(value);
        applyStyle("font-family", picked ? brandFamily(picked) : fontFamily(value));
      }}
    />
  );
}
