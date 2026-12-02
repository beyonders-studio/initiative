import { $getSelectionStyleValueForProperty } from "@lexical/selection";
import { $isRangeSelection, type BaseSelection } from "lexical";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { useApplyStyle } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { FONTS, fontName } from "@/ui/fonts";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/ui/select";

/** The menu's value for the editor's own font, which sets none. */
const DEFAULT = "default";

/** The font the selection is set in, and the fonts it can be set in. */
export function FontFamilyToolbarPlugin() {
  const { t } = useTranslation("editor");
  const applyStyle = useApplyStyle();
  const [family, setFamily] = useState("");

  const $updateToolbar = (selection: BaseSelection) => {
    if ($isRangeSelection(selection)) {
      setFamily($getSelectionStyleValueForProperty(selection, "font-family", ""));
    }
  };

  useUpdateToolbarHandler($updateToolbar);

  return (
    <Select
      value={family || DEFAULT}
      onValueChange={(value) => applyStyle("font-family", value === DEFAULT ? "" : value)}
    >
      <SelectTrigger className="h-8! w-min gap-1" aria-label={t("font")}>
        {/* Named by the font it names first, so text pasted in a font the
            menu does not offer still says which. */}
        <span style={{ fontFamily: family || undefined }}>
          {family ? fontName(family) : t("fontDefault")}
        </span>
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={DEFAULT}>{t("fontDefault")}</SelectItem>
        {FONTS.map((font) => (
          <SelectItem key={font.name} value={font.family} style={{ fontFamily: font.family }}>
            {font.name}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
