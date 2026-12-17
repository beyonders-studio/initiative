import type { LexicalEditor } from "lexical";
import { lazy, Suspense } from "react";

import { INSERT_SHAPE_COMMAND } from "@/ui/editor/extensions/shapes-extension";
import { ShapeNode } from "@/ui/editor/nodes/shape-node";
import { themeColor } from "@/ui/lib/theme-colors";
import { useFileTheme } from "@/ui/theme";

// The shapes' geometry loads with the gallery, not with the editor.
const ShapeGallery = lazy(() =>
  import("@/ui/shape-gallery").then(({ ShapeGallery }) => ({ default: ShapeGallery }))
);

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
