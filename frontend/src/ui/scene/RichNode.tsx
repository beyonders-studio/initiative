/**
 * A `rich` node, drawn read-only by the kit's own editor. Its own module, so
 * the editor loads only for a scene that holds one.
 */

import { buildEditorFromExtensions, getExtensionDependencyFromEditor } from "@lexical/extension";
import { $convertFromMarkdownString } from "@lexical/markdown";
import { configExtension, defineExtension } from "lexical";
import { useMemo } from "react";

import { documentExtension } from "@/ui/editor/document-extension";
import { Editor } from "@/ui/editor/editor";
import { ImagesExtension } from "@/ui/editor/extensions/images-extension";
import { MarkdownShortcutsExtension } from "@/ui/editor/extensions/markdown-shortcuts-extension";
import { host } from "@/ui/host";

import { parseRichDoc } from "./richDoc";
import type { SceneNode } from "./sceneSpec";

type Node = Extract<SceneNode, { kind: "rich" }>;

const headless = () =>
  buildEditorFromExtensions(documentExtension({ collaborative: false, editable: false }));

/** Markdown as the editor reads it, then checked as a page is. */
const fromMarkdown = (markdown: string) => {
  const editor = headless();
  const { output: transformers } = getExtensionDependencyFromEditor(
    editor,
    MarkdownShortcutsExtension
  );
  editor.update(() => $convertFromMarkdownString(markdown, transformers), { discrete: true });
  return parseRichDoc(editor.getEditorState().toJSON());
};

/** Pictures drawn from the community's uploads, as the host addresses them. */
const pictures = defineExtension({
  name: "@initiative/scene-pictures",
  dependencies: [
    configExtension(ImagesExtension, {
      resolveSrc: (src: string) => host.uploadUrl?.(src) ?? src,
    }),
  ],
});

/** The doc as the editor reads it back, which keeps a node only with values
 *  of the types it takes; `null` where it can't read the doc. */
const readable = (doc: unknown) => {
  try {
    return headless()
      .parseEditorState(doc as never)
      .toJSON();
  } catch {
    return null;
  }
};

export default function RichNode({ node }: { node: Node }) {
  const doc = useMemo(() => readable(node.doc ?? fromMarkdown(node.markdown ?? "")), [node]);
  // The editor reads its content once, when it is made: new words make a new one.
  const key = useMemo(() => JSON.stringify(doc), [doc]);
  if (!doc) return null;
  return (
    <Editor
      key={key}
      editorSerializedState={doc as never}
      readOnly
      showToolbar={false}
      variant="post"
      compact
      extension={pictures}
    />
  );
}
