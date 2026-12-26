/**
 * A `rich` node, drawn read-only by the kit's own editor. Its own module, so
 * the editor loads only for a scene that holds one.
 */

import { buildEditorFromExtensions, getExtensionDependencyFromEditor } from "@lexical/extension";
import { configExtension, defineExtension } from "lexical";
import { useMemo } from "react";

import { documentExtension } from "@/ui/editor/document-extension";
import { Editor } from "@/ui/editor/editor";
import { ImagesExtension } from "@/ui/editor/extensions/images-extension";
import { MarkdownShortcutsExtension } from "@/ui/editor/extensions/markdown-shortcuts-extension";
import { $importMarkdown } from "@/ui/editor/transformers/markdown-list-transformer";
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
  editor.update(() => $importMarkdown(markdown, transformers), { discrete: true });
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
      // A scene's body text, spaced by the scene rather than by a page: its
      // headings sit under the widget's title, which is larger than any of
      // them, and a checklist's boxes line up with the words above them.
      className="text-sm [&_:is(h1,h2,h3,h4,h5,h6)]:mt-3 [&_[contenteditable]]:py-0 [&_h1]:text-base [&_h2]:text-base [&_h3]:text-sm [&_h4]:text-sm [&_h5]:text-sm [&_h6]:text-sm [&_li[aria-checked]]:mx-0 [&_li[aria-checked]]:before:top-1 [&_li[aria-checked]]:after:top-2 [&_li]:leading-6 [&_p:not(:first-child)]:mt-3 [&_p]:leading-6"
      readOnly
      showToolbar={false}
      variant="post"
      compact
      extension={pictures}
    />
  );
}
