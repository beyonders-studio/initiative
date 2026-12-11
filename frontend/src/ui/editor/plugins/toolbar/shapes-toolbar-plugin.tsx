import type { LexicalEditor } from "lexical";
import { ChevronDownIcon } from "lucide-react";
import { lazy, Suspense, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { INSERT_SHAPE_COMMAND } from "@/ui/editor/extensions/shapes-extension";
import { ShapeNode } from "@/ui/editor/nodes/shape-node";
import { themeColor } from "@/ui/lib/theme-colors";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";
import { useFileTheme } from "@/ui/theme";

// The shapes' geometry loads with the gallery, not with the editor.
const gallery = () => import("@/ui/shape-gallery");
const ShapeGallery = lazy(() => gallery().then(({ ShapeGallery }) => ({ default: ShapeGallery })));
const ShapeIcon = lazy(() => gallery().then(({ ShapeIcon }) => ({ default: ShapeIcon })));

/** Whether shapes go in where the caret is: not in a caption or a shape's
 *  own text, whose editors hold none. */
export const takesShapes = (editor: LexicalEditor) => editor.hasNodes([ShapeNode]);

/**
 * Insert › Shapes: every shape, the lines included. The one picked goes in at
 * the caret, an inch square, in the file's primary color outlined a step
 * darker, or in blue where the file has no theme; then `onInserted`.
 */
export function InsertShapeGallery({
  editor,
  onInserted,
}: {
  editor: LexicalEditor;
  onInserted: () => void;
}) {
  const fileTheme = useFileTheme();
  return (
    <Suspense fallback={<div className="h-96 w-72" />}>
      <ShapeGallery
        value={null}
        withOpen
        onPick={(shape) => {
          editor.dispatchCommand(INSERT_SHAPE_COMMAND, {
            shape,
            fill: fileTheme ? themeColor("primary") : "blue",
            outline: fileTheme ? themeColor("primary", "darker-50") : "",
          });
          onInserted();
        }}
      />
    </Suspense>
  );
}

/** The toolbar's Shapes button: Insert › Shapes' gallery, in a popover. */
export function ShapesToolbarPlugin() {
  const { t } = useTranslation("editor");
  const { activeEditor } = useToolbarContext();
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          aria-label={t("shapes")}
          title={t("shapes")}
          disabled={!takesShapes(activeEditor)}
          className="w-auto gap-0.5 px-1.5"
        >
          <Suspense fallback={<span className="size-4" />}>
            <ShapeIcon shape="star5" width={14} height={14} />
          </Suspense>
          <ChevronDownIcon className="size-3 opacity-60" />
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        className="w-80"
        // Back to the text, where the new shape is selected.
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          activeEditor.focus();
        }}
      >
        <InsertShapeGallery editor={activeEditor} onInserted={() => setOpen(false)} />
      </PopoverContent>
    </Popover>
  );
}
