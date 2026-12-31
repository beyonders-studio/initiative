/**
 * The fields a brand's and a file theme's colors and fonts are set with: the
 * community's brand settings, and Customize in a document or a spreadsheet.
 */

import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { ColorPickerPopover } from "@/ui/color-picker-popover";
import { DEFAULT_FONT_NAME } from "@/ui/fonts";
import { type BrandColorRole, host } from "@/ui/host";
import { Label } from "@/ui/label";
import { colorHex } from "@/ui/lib/colors";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { FileThemeContext } from "@/ui/theme";

/** One role's color, kept as a hex: a preset picked here is its light value.
 *  The picker offers no file theme's colors, even inside a file: a theme's
 *  own colors are hexes. */
export const ThemeColorField = ({
  id,
  role,
  value,
  disabled,
  onChange,
}: {
  id: string;
  role: BrandColorRole;
  value: string;
  disabled?: boolean;
  onChange: (hex: string) => void;
}) => {
  const { t } = useTranslation("ui");
  const label = t(`brandRole.${role}`);
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      <FileThemeContext.Provider value={null}>
        <ColorPickerPopover
          required
          id={id}
          value={value}
          disabled={disabled}
          onChangeComplete={(next) => {
            const hex = colorHex(next);
            if (hex) onChange(hex);
          }}
          triggerLabel={label}
        />
      </FileThemeContext.Provider>
    </div>
  );
};

/** A font picked from the app's own and the menu's, each shown in itself;
 *  `children` are choices of the caller's own, listed first. */
export const FontSelect = ({
  id,
  value,
  disabled,
  onValueChange,
  children,
}: {
  id: string;
  value: string;
  disabled?: boolean;
  onValueChange: (value: string) => void;
  children?: ReactNode;
}) => (
  <Select value={value} onValueChange={onValueChange} disabled={disabled}>
    <SelectTrigger id={id} className="w-56">
      <SelectValue />
    </SelectTrigger>
    <SelectContent>
      {children}
      <SelectItem value={DEFAULT_FONT_NAME}>{DEFAULT_FONT_NAME}</SelectItem>
      {host.fonts.map((offered) => (
        <SelectItem key={offered.name} value={offered.name} style={{ fontFamily: offered.family }}>
          {offered.name}
        </SelectItem>
      ))}
    </SelectContent>
  </Select>
);
