import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { ContentEditable } from "@lexical/react/LexicalContentEditable";
import { LexicalExtensionComposer } from "@lexical/react/LexicalExtensionComposer";
import { DRAG_DROP_PASTE } from "@lexical/rich-text";
import { $dfs } from "@lexical/utils";
import { waitFor } from "@testing-library/react";
import {
  $getRoot,
  $insertNodes,
  configExtension,
  defineExtension,
  type LexicalEditor,
  PASTE_TAG,
} from "lexical";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderPage } from "@/__tests__/helpers/render";
import { documentExtension } from "@/ui/editor/document-extension";
import { ImagesExtension } from "@/ui/editor/extensions/images-extension";
import { $createImageNode, $isImageNode } from "@/ui/editor/nodes/image-node";
import { DragDropPastePlugin } from "@/ui/editor/plugins/drag-drop-paste-plugin";
import { host } from "@/ui/host";

const upload = vi.fn<(file: File) => Promise<string>>();

const extension = defineExtension({
  name: "@test/paste",
  dependencies: [
    documentExtension({ collaborative: false, editable: true }),
    configExtension(ImagesExtension, { useUpload: () => upload }),
  ],
});

let editor: LexicalEditor | undefined;

function Grab(): null {
  [editor] = useLexicalComposerContext();
  return null;
}

const pictureSources = (page: LexicalEditor) =>
  page.read(() =>
    $dfs()
      .map(({ node }) => node)
      .filter($isImageNode)
      .map((picture) => picture.getSrc())
  );

/** The page's editor, once the page is drawn. */
const mounted = async () => {
  await waitFor(() => expect(editor).toBeDefined());
  return editor as LexicalEditor;
};

describe("a picture pasted or dropped into a page", () => {
  beforeEach(() => {
    editor = undefined;
    upload.mockReset();
    vi.spyOn(host.toast, "error").mockImplementation(() => {});
    renderPage(() => (
      <LexicalExtensionComposer extension={extension} contentEditable={<ContentEditable />}>
        <Grab />
        <DragDropPastePlugin />
      </LexicalExtensionComposer>
    ));
  });

  it("goes in by the address it is stored at, never as its bytes", async () => {
    upload.mockResolvedValue("/uploads/1/shot.png");
    const page = await mounted();
    page.dispatchCommand(DRAG_DROP_PASTE, [new File(["png"], "shot.png", { type: "image/png" })]);
    await waitFor(() => expect(pictureSources(page)).toEqual(["/uploads/1/shot.png"]));
    expect(upload).toHaveBeenCalledOnce();
  });

  it("says so when it can't be stored, and leaves other files alone", async () => {
    upload.mockRejectedValue(new Error("too large"));
    const page = await mounted();
    page.dispatchCommand(DRAG_DROP_PASTE, [
      new File(["png"], "shot.png", { type: "image/png" }),
      new File(["text"], "notes.txt", { type: "text/plain" }),
    ]);
    await waitFor(() => expect(host.toast.error).toHaveBeenCalledOnce());
    expect(upload).toHaveBeenCalledOnce();
    expect(pictureSources(page)).toEqual([]);
  });

  it("stores a picture pasted inside HTML, which arrives as its bytes", async () => {
    upload.mockResolvedValue("/uploads/1/from-html.png");
    const page = await mounted();
    page.update(
      () => {
        $getRoot().selectEnd();
        $insertNodes([
          $createImageNode({ altText: "", src: "data:image/png;base64,iVBORw0KGgo=" }),
        ]);
      },
      { tag: PASTE_TAG }
    );
    await waitFor(() => expect(pictureSources(page)).toEqual(["/uploads/1/from-html.png"]));
    expect(upload.mock.calls[0][0].type).toBe("image/png");
  });
});
