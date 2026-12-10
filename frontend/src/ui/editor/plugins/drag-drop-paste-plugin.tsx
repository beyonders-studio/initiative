import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { DRAG_DROP_PASTE } from "@lexical/rich-text";
import { isMimeType, mergeRegister } from "@lexical/utils";
import { $getNodeByKey, COMMAND_PRIORITY_LOW, HISTORY_MERGE_TAG, PASTE_TAG } from "lexical";
import { useEffect } from "react";
import { useTranslation } from "react-i18next";

import { ImagesExtension, INSERT_IMAGE_COMMAND } from "@/ui/editor/extensions/images-extension";
import { $isImageNode, ImageNode } from "@/ui/editor/nodes/image-node";
import { host } from "@/ui/host";

/** Pictures pasted or dropped into the page are stored where the host keeps
 *  pictures, as one put in from the insert dialog is, and go in where the
 *  caret is once stored. A picture pasted inside HTML or another page's
 *  content, which arrives as its bytes, is stored the same way and then drawn
 *  from there. Where the host stores none, the page takes none. */
export function DragDropPastePlugin(): null {
  const [editor] = useLexicalComposerContext();
  const upload = useExtensionDependency(ImagesExtension).config.useUpload();
  const { t } = useTranslation("editor");
  useEffect(() => {
    if (!upload) return;
    const notAdded = () => host.toast.error(t("pictureNotAdded"));
    return mergeRegister(
      editor.registerCommand(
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
            if (stored.some((result) => result.status === "rejected")) notAdded();
          });
          return true;
        },
        COMMAND_PRIORITY_LOW
      ),
      // Only the paste itself: a picture a collaborator pasted arrives with
      // their stored address, and one the page opened with is left as it is.
      editor.registerMutationListener(
        ImageNode,
        (mutations, { updateTags }) => {
          if (!updateTags.has(PASTE_TAG)) return;
          for (const [key, mutation] of mutations) {
            if (mutation !== "created") continue;
            const src = editor.read(() => {
              const node = $getNodeByKey(key);
              return $isImageNode(node) ? node.getSrc() : "";
            });
            if (!src.startsWith("data:image/")) continue;
            // Merged into the paste's undo step, so undoing and redoing it
            // never brings the bytes back.
            void fetch(src)
              .then((response) => response.blob())
              .then((blob) => upload(new File([blob], "pasted", { type: blob.type })))
              .then(
                (stored) =>
                  editor.update(
                    () => {
                      const node = $getNodeByKey(key);
                      if ($isImageNode(node)) node.setSrc(stored);
                    },
                    { tag: HISTORY_MERGE_TAG }
                  ),
                () => {
                  editor.update(() => $getNodeByKey(key)?.remove(), { tag: HISTORY_MERGE_TAG });
                  notAdded();
                }
              );
          }
        },
        { skipInitialization: true }
      )
    );
  }, [editor, upload, t]);
  return null;
}
