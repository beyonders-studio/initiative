/**
 * The backend's records the kit reads through its host: the preset colors, a
 * file theme's colors, the cell and table styles and the fonts (`tools.json`). The browser hands them over at boot
 * (`kitHost.ts`), and so does the server's editor, which would otherwise read
 * a cell's preset color or cell style as unknown and leave it out of what it
 * writes.
 */
import records from "@/api/generated/tools.json";
import type { CellStyleSpec } from "@/ui/cell-format";
import type { Host } from "@/ui/host";
import type { ThemeSlot } from "@/ui/lib/theme-colors";
import type { TableStyleSpec } from "@/ui/table-style";

export const kitRecords = {
  presets: { colors: records.preset_colors, order: records.preset_rainbow },
  themeSlots: records.theme_slots as unknown as readonly ThemeSlot[],
  cellStyles: records.cell_styles as readonly CellStyleSpec[],
  tableStyles: records.table_styles as readonly TableStyleSpec[],
  fonts: records.fonts,
} satisfies Partial<Host>;
