import { $wrapNodeInElement } from "@lexical/utils";
import {
  $createParagraphNode,
  $insertNodes,
  $isRootOrShadowRoot,
  COMMAND_PRIORITY_EDITOR,
  createCommand,
  defineExtension,
  type LexicalCommand,
  type LexicalEditor,
  safeCast,
} from "lexical";

import type { ShowModal } from "@/ui/editor/editor-hooks/use-modal";
import { $createImageNode, ImageNode, type ImagePayload } from "@/ui/editor/nodes/image-node";

export type InsertImagePayload = Readonly<ImagePayload>;

export const INSERT_IMAGE_COMMAND: LexicalCommand<InsertImagePayload> =
  createCommand("INSERT_IMAGE_COMMAND");

/** Where the document's pictures come from, which the host decides. */
export interface ImagesConfig {
  /** Asks for a picture and puts it in with `INSERT_IMAGE_COMMAND`. The toolbar
   *  and the `/` menu offer a picture only when there is one. */
  insert: ((editor: LexicalEditor, showModal: ShowModal) => void) | null;
  /** The address a stored picture is drawn from; at `display` size, the
   *  copy a page draws where the host keeps one. */
  resolveSrc: (src: string, size?: "display") => string;
  /** Whether a picture may become the document's featured image, where the
   *  page offers one (`FeaturedImageProvider`). */
  canBeFeatured: (src: string) => boolean;
  /** Where an edited picture is stored, giving back its address. A hook. A
   *  picture is edited only where there is one. */
  useUpload: () => ((file: File) => Promise<string>) | null;
}

export const ImagesExtension = defineExtension({
  name: "@initiative/images",
  nodes: [ImageNode],
  config: safeCast<ImagesConfig>({
    insert: null,
    resolveSrc: (src) => src,
    canBeFeatured: () => true,
    useUpload: () => null,
  }),
  // A picture is moved by its frame (`Resizer`), which keeps the node.
  register: (editor) =>
    editor.registerCommand<InsertImagePayload>(
      INSERT_IMAGE_COMMAND,
      (payload) => {
        const imageNode = $createImageNode(payload);
        $insertNodes([imageNode]);
        if ($isRootOrShadowRoot(imageNode.getParentOrThrow())) {
          $wrapNodeInElement(imageNode, $createParagraphNode).selectEnd();
        }
        return true;
      },
      COMMAND_PRIORITY_EDITOR
    ),
});
