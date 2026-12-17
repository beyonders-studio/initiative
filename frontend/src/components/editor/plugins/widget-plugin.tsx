/**
 * Placing a dashboard widget in a document: the `/` menu's and the Insert
 * tab's Widget open the dashboard's own picker, and the widget lands at the
 * caret with its settings open, as one added to a dashboard asks to be set up.
 */

import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import type { TFunction } from "i18next";
import { COMMAND_PRIORITY_EDITOR, createCommand, type LexicalCommand } from "lexical";
import { BarChart3 } from "lucide-react";
import { lazy, Suspense, useEffect, useState } from "react";

import { ComponentPickerOption } from "@/ui/editor/plugins/picker/component-picker-option";
import type { HostAction } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { RibbonIcon } from "@/ui/ribbon-icons";

export const INSERT_WIDGET_COMMAND: LexicalCommand<void> = createCommand("INSERT_WIDGET_COMMAND");

// Loaded when somebody asks for a widget, so the picker and the settings
// dialog stay out of the editor's chunk.
const WidgetInsert = lazy(() => import("@/components/editor/plugins/widget-insert"));

export function WidgetPlugin() {
  const [editor] = useLexicalComposerContext();
  const [asked, setAsked] = useState(false);

  useEffect(
    () =>
      editor.registerCommand(
        INSERT_WIDGET_COMMAND,
        () => {
          setAsked(true);
          return true;
        },
        COMMAND_PRIORITY_EDITOR
      ),
    [editor]
  );

  return asked ? (
    <Suspense fallback={null}>
      <WidgetInsert onDone={() => setAsked(false)} />
    </Suspense>
  ) : null;
}

/** The `/` menu's Widget. */
export function WidgetPickerPlugin(t: TFunction<"editor">): ComponentPickerOption {
  return new ComponentPickerOption(t("widgets.insert"), {
    icon: <BarChart3 className="size-4" />,
    keywords: ["widget", "chart", "graph", "stat", "table", "dashboard"],
    onSelect: (_, editor) => editor.dispatchCommand(INSERT_WIDGET_COMMAND, undefined),
  });
}

/** The Insert tab's Widget. */
export const widgetInsertAction = (t: TFunction<"editor">): HostAction => ({
  id: "widget",
  label: t("widgets.insert"),
  icon: <RibbonIcon name="widget" />,
  run: (editor) => editor.dispatchCommand(INSERT_WIDGET_COMMAND, undefined),
});
