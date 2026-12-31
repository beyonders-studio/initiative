/**
 * The fields a brand's and a file theme's colors and fonts are set with: the
 * community's brand settings, and Customize in a document or a spreadsheet.
 */

import "@/ui/font-faces";

import type { ReactNode } from "react";

import { ColorPickerPopover } from "@/ui/color-picker-popover";
import { FontSample } from "@/ui/font-sample";
import { host } from "@/ui/host";
import { Label } from "@/ui/label";
import { colorHex } from "@/ui/lib/colors";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { FileThemeContext } from "@/ui/theme";

/** One color of a brand or a theme, kept as a hex: a preset picked here is its light value.
 *  The picker offers no file theme's colors, even inside a file: a theme's
 *  own colors are hexes. */
export const ThemeColorField = ({
  id,
  label,
  value,
  disabled,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  disabled?: boolean;
  onChange: (hex: string) => void;
}) => {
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

/** A font picked from those the menus offer, each shown in itself;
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
      {host.fonts.map((offered) => (
        <SelectItem key={offered.name} value={offered.name}>
          <FontSample family={offered.family}>{offered.name}</FontSample>
        </SelectItem>
      ))}
    </SelectContent>
  </Select>
);
