import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { DRAG_DROP_PASTE } from "@lexical/rich-text";
import { isMimeType } from "@lexical/utils";
import { COMMAND_PRIORITY_LOW } from "lexical";
import { useEffect } from "react";
import { useTranslation } from "react-i18next";

import { ImagesExtension, INSERT_IMAGE_COMMAND } from "@/ui/editor/extensions/images-extension";
import { host } from "@/ui/host";

/** Pictures pasted or dropped into the page are stored where the host keeps
 *  pictures, as one put in from the insert dialog is, and go in where the
 *  caret is once stored. Where the host stores none, the page takes none. */
export function DragDropPastePlugin(): null {
  const [editor] = useLexicalComposerContext();
  const upload = useExtensionDependency(ImagesExtension).config.useUpload();
  const { t } = useTranslation("editor");
  useEffect(() => {
    if (!upload) return;
    return editor.registerCommand(
      DRAG_DROP_PASTE,
      (files) => {
        const pictures = files.filter((file) => isMimeType(file, ["image/"]));
        void Promise.allSettled(pictures.map(upload)).then((stored) => {
          stored.forEach((result, index) => {
            if (result.status === "fulfilled") {
              editor.dispatchCommand(INSERT_IMAGE_COMMAND, {
                altText: pictures[index].name,
                src: result.value,
              });
            }
          });
          if (stored.some((result) => result.status === "rejected")) {
            host.toast.error(t("pictureNotAdded"));
          }
        });
        return true;
      },
      COMMAND_PRIORITY_LOW
    );
  }, [editor, upload, t]);
  return null;
}
