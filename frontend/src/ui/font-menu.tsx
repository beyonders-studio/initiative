import "@/ui/font-faces";

import { ChevronDownIcon } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { cellBrandRole } from "@/ui/cell-format";
import { Combobox, type ComboboxItem } from "@/ui/combobox";
import { DEFAULT_FONT_NAME, fontFamily } from "@/ui/fonts";
import { BRAND_FONT_ROLES, brandFamily, host, useBrand } from "@/ui/host";
import { collator } from "@/ui/lib/intl";
import { themeFamily, useFileTheme } from "@/ui/theme";

/**
 * The font a document's words or a spreadsheet's cells are set in, picked from
 * a list with a search. The theme's Heading and Body fonts come first: words
 * set in one follow the theme. Below a line is every font by its own name, the
 * community's among them, which stays whatever the theme.
 *
 * `value` is a font's name, or a role as a cell keeps one (`brand:heading`).
 */
export const FontMenu = ({
  value,
  label,
  disabled,
  onChange,
}: {
  value: string;
  label: string;
  disabled?: boolean;
  onChange: (value: string) => void;
}) => {
  const { t } = useTranslation("ui");
  const brand = useBrand();
  const fileTheme = useFileTheme();

  const roles: ComboboxItem[] =
    fileTheme || brand
      ? BRAND_FONT_ROLES.map((role) => ({
          value: `brand:${role}`,
          label:
            fileTheme?.theme.fonts[role] ??
            // A role the community set no font for is the app's own.
            brand?.fonts.find((font) => font.role === role)?.name ??
            DEFAULT_FONT_NAME,
          hint: t(`brandRole.${role}`),
          font: fileTheme ? themeFamily(fileTheme, role) : brandFamily(role),
        }))
      : [];
  const role = cellBrandRole(value);
  const names = new Set([
    DEFAULT_FONT_NAME,
    ...host.fonts.map((font) => font.name),
    ...(brand?.fonts.map((font) => font.name) ?? []),
    // One a file brought in that the menu does not offer.
    ...(role ? [] : [value]),
  ]);
  const fonts = [...names].sort(collator().compare).map((name) => ({
    value: name,
    label: name,
    group: t("allFonts"),
    font: fontFamily(name),
  }));
  const items = [...roles, ...fonts];
  const shown = items.find((item) => item.value === value);

  return (
    <Combobox
      items={items}
      value={value}
      onValueChange={onChange}
      disabled={disabled}
      separated
      trigger={
        <Button
          type="button"
          variant="outline"
          role="combobox"
          aria-label={label}
          disabled={disabled}
          className="h-8 w-36 justify-between gap-1 px-2 font-normal shadow-none"
        >
          <span className="truncate" style={{ fontFamily: shown?.font }}>
            {shown?.label ?? (role && t(`brandRole.${role}`))}
          </span>
          <ChevronDownIcon className="size-4 opacity-50" aria-hidden />
        </Button>
      }
    />
  );
};
