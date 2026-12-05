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

/** Markdown as the editor reads it, then checked as a page is. */
const fromMarkdown = (markdown: string) => {
  const editor = buildEditorFromExtensions(
    documentExtension({ collaborative: false, editable: false })
  );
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

export default function RichNode({ node }: { node: Node }) {
  const doc = useMemo(() => node.doc ?? fromMarkdown(node.markdown ?? ""), [node]);
  // The editor reads its content once, when it is made: new words make a new one.
  const key = useMemo(() => JSON.stringify(doc), [doc]);
  return (
    <Editor
      key={key}
      editorSerializedState={doc as never}
      // Under a widget's title, which is larger than any heading in it.
      className="[&_:is(h1,h2,h3,h4,h5,h6)]:mt-3 [&_h1]:text-base [&_h2]:text-base [&_h3]:text-sm [&_h4]:text-sm [&_h5]:text-sm [&_h6]:text-sm"
      readOnly
      showToolbar={false}
      variant="post"
      compact
      extension={pictures}
    />
  );
}
