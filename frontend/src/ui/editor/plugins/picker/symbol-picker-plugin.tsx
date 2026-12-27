import type { TFunction } from "i18next";
import { CONTROLLED_TEXT_INSERTION_COMMAND, type LexicalEditor } from "lexical";
import { OmegaIcon } from "lucide-react";
import { type ComponentProps, lazy, Suspense } from "react";

import { ComponentPickerOption } from "@/ui/editor/plugins/picker/component-picker-option";

// The symbols load with the gallery, not with the editor.
const LazyGallery = lazy(() =>
  import("@/ui/symbol-gallery").then(({ SymbolGallery }) => ({ default: SymbolGallery }))
);

export const SymbolGallery = (props: ComponentProps<typeof LazyGallery>) => (
  <Suspense fallback={<div className="h-96 w-76" />}>
    <LazyGallery {...props} />
  </Suspense>
);

/** Insert › Symbol. The character picked goes in at the caret, as if typed; then
 *  `onInserted`. */
export const InsertSymbolGallery = ({
  editor,
  onInserted,
}: {
  editor: LexicalEditor;
  onInserted: () => void;
}) => (
  <SymbolGallery
    onPick={(symbol) => {
      editor.dispatchCommand(CONTROLLED_TEXT_INSERTION_COMMAND, symbol);
      onInserted();
    }}
  />
);

/** A symbol the keyboard lacks, picked from a dialog. */
export function SymbolPickerPlugin(t: TFunction<"editor">) {
  return new ComponentPickerOption(t("symbol"), {
    icon: <OmegaIcon className="size-4" />,
    keywords: ["symbol", "special character", "currency", "math", "arrow", "greek", "accent"],
    onSelect: (_, editor, showModal) =>
      showModal(t("symbol"), (onClose) => (
        <InsertSymbolGallery editor={editor} onInserted={onClose} />
      )),
  });
}
