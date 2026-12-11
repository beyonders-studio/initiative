import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { $createParagraphNode, $getRoot, type LexicalEditor } from "lexical";
import { useEffect, useEffectEvent, useRef } from "react";

/** Tags the nested editor's update that shows the node's state, so it is not
 *  written back onto the node as an edit. */
const FROM_NODE = "nested-from-node";

/**
 * Keeps a node's nested editor (a picture's caption, a shape's text) and the
 * state the node keeps for it, as JSON, the same. The state is what
 * collaboration carries and the document saves, and the nested editor shows
 * it: one written elsewhere (another collaborator, a node made by
 * collaboration) arrives as a new `state`, and what is typed is handed to
 * `$write`, inside an update of the node's editor.
 *
 * It is written in only while `editing`: a suggestion carries the document's
 * own words, so a caption or a shape's text is read-only while suggesting, as
 * it is while viewing. Its composer leaves this to the hook
 * (`skipEditableListener`), which would otherwise follow the document's.
 */
export function useNestedEditorState(
  nested: LexicalEditor,
  state: string,
  editing: boolean,
  $write: (state: string) => void
): void {
  const [editor] = useLexicalComposerContext();
  const $onTyped = useEffectEvent($write);
  // The state last shown or written from here, so the echo of an edit is not
  // shown again over what has been typed since.
  const shownRef = useRef<string | null>(null);

  useEffect(() => nested.setEditable(editing), [nested, editing]);

  useEffect(() => {
    if (state === shownRef.current) return;
    shownRef.current = state;
    if (state === JSON.stringify(nested.getEditorState().toJSON())) return;
    let next: ReturnType<LexicalEditor["parseEditorState"]> | null = null;
    try {
      next = state ? nested.parseEditorState(state) : null;
    } catch {
      // Written by something other than this editor, with nodes it does not
      // have: it shows nothing rather than the page failing.
      return;
    }
    // A text nobody wrote is stored as nothing, or as a root with nothing in
    // it, which Lexical refuses as a state. The nested editor starts out
    // showing that; one undone back to it shows an empty paragraph, not the
    // words it had.
    if (!next || next.isEmpty()) {
      if (!nested.getEditorState().isEmpty()) {
        nested.update(() => $getRoot().clear().append($createParagraphNode()), { tag: FROM_NODE });
      }
      return;
    }
    nested.setEditorState(next, { tag: FROM_NODE });
  }, [nested, state]);

  useEffect(
    () =>
      nested.registerUpdateListener(({ editorState, tags, dirtyElements, dirtyLeaves }) => {
        if (tags.has(FROM_NODE) || (dirtyElements.size === 0 && dirtyLeaves.size === 0)) return;
        const next = JSON.stringify(editorState.toJSON());
        shownRef.current = next;
        editor.update(() => $onTyped(next));
      }),
    [nested, editor]
  );
}
