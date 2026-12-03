import { $getSelectionStyleValueForProperty } from "@lexical/selection";
import { $isRangeSelection, type BaseSelection } from "lexical";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { TOOLBAR_SELECT, useApplyStyle } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { brandRoleOf, DEFAULT_FONT_NAME, FONTS, fontName } from "@/ui/fonts";
import { brandFamily, useBrand } from "@/ui/host";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/ui/select";

/** The menu's value for the editor's own font, which sets none. */
const DEFAULT = "default";

/** The font the selection is set in, and the fonts it can be set in: the
 *  community's first, then the editor's own. */
export function FontFamilyToolbarPlugin() {
  const { t } = useTranslation(["editor", "ui"]);
  const brand = useBrand();
  const applyStyle = useApplyStyle();
  const [family, setFamily] = useState("");

  const $updateToolbar = (selection: BaseSelection) => {
    if ($isRangeSelection(selection)) {
      setFamily($getSelectionStyleValueForProperty(selection, "font-family", ""));
    }
  };

  useUpdateToolbarHandler($updateToolbar);

  const role = brandRoleOf(family);

  return (
    <Select
      value={family || DEFAULT}
      onValueChange={(value) => applyStyle("font-family", value === DEFAULT ? "" : value)}
    >
      <SelectTrigger className={`${TOOLBAR_SELECT} w-36`} aria-label={t("font")}>
        {/* Named by the font it names first, so text pasted in a font the
            menu does not offer still says which. A brand font goes by the
            community's name for it, or by its role where it set none. */}
        <span className="truncate" style={{ fontFamily: family || undefined }}>
          {role
            ? (brand?.fonts.find((font) => font.role === role)?.name ?? t(`ui:brandRole.${role}`))
            : family
              ? fontName(family)
              : t("fontDefault", { font: DEFAULT_FONT_NAME })}
        </span>
      </SelectTrigger>
      <SelectContent>
        {brand?.fonts.map((font) => (
          <SelectItem key={font.role} value={brandFamily(font.role)}>
            <span style={{ fontFamily: brandFamily(font.role) }}>{font.name}</span>{" "}
            <span className="ml-1 text-muted-foreground text-xs">
              {t(`ui:brandRole.${font.role}`)}
            </span>
          </SelectItem>
        ))}
        <SelectItem value={DEFAULT}>{t("fontDefault", { font: DEFAULT_FONT_NAME })}</SelectItem>
        {FONTS.map((font) => (
          <SelectItem key={font.name} value={font.family} style={{ fontFamily: font.family }}>
            {font.name}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
