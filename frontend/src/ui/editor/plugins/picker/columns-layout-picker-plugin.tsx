import type { TFunction } from "i18next";

import { COLUMN_LAYOUTS, INSERT_LAYOUT_COMMAND } from "@/ui/editor/plugins/layout-plugin";
import { ComponentPickerOption } from "@/ui/editor/plugins/picker/component-picker-option";

/** One "/" entry per column layout, so it is chosen as it is made. */
export function ColumnsLayoutPickerPlugins(t: TFunction<"editor">) {
  return COLUMN_LAYOUTS.map(
    ({ label, Icon, template }) =>
      new ComponentPickerOption(t(label), {
        icon: <Icon className="size-4" />,
        keywords: ["columns", "layout", "grid", t("columnsLayout")],
        onSelect: (_, editor) => editor.dispatchCommand(INSERT_LAYOUT_COMMAND, template),
      })
  );
}
