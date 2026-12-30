import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { useSignalValue } from "@lexical/react/useExtensionSignalValue";
import { useLexicalEditable } from "@lexical/react/useLexicalEditable";
import { mergeRegister } from "@lexical/utils";
import { useEffect, useState } from "react";

import {
  $listSuggestions,
  $selectMarked,
  $settle,
  $suggestionOf,
  type SuggestionSummary,
} from "./suggestion";
import { type SuggestionMode, SuggestionsExtension } from "./suggestions-extension";
import {
  $commentsOf,
  $listCommentedWords,
  $removeComment,
  type CommentedWords,
} from "./word-comments";

interface Marked {
  list: SuggestionSummary[];
  commented: CommentedWords[];
}

const $listMarked = (): Marked => ({
  list: $listSuggestions(),
  commented: $listCommentedWords(),
});

const same = (a: Marked, b: Marked) => JSON.stringify(a) === JSON.stringify(b);

/**
 * The document's suggestions and the words it has comments on, and what may
 * be done with them, for a component inside the editor: each list in the
 * order they appear, read again as the document changes; the mode; the one
 * picked; accepting and rejecting; and starting a comment.
 */
export function useSuggestions() {
  const [editor] = useLexicalComposerContext();
  const { output } = useExtensionDependency(SuggestionsExtension);
  const mode = useSignalValue(output.mode);
  const chosen = useSignalValue(output.chosen);
  const by = useSignalValue(output.by);
  const canSuggest = useSignalValue(output.canSuggest);
  const shown = useSignalValue(output.shown);
  const editable = useLexicalEditable();
  const wordComments = useSignalValue(output.wordComments);
  const resolvedShown = useSignalValue(output.resolvedShown);
  const drafting = useSignalValue(output.drafting);
  const [{ list, commented }, setMarked] = useState(() =>
    editor.getEditorState().read($listMarked)
  );

  useEffect(() => {
    let frame = 0;
    const read = () => {
      frame = 0;
      const next = editor.getEditorState().read($listMarked);
      setMarked((previous) => (same(previous, next) ? previous : next));
    };
    read();
    return mergeRegister(
      editor.registerUpdateListener(({ dirtyElements, dirtyLeaves }) => {
        // Read once a frame at most, and not for a caret that only moved.
        if ((dirtyElements.size > 0 || dirtyLeaves.size > 0) && frame === 0) {
          frame = requestAnimationFrame(read);
        }
      }),
      () => cancelAnimationFrame(frame)
    );
  }, [editor]);

  const settle = (accept: boolean, id?: string) => editor.update(() => $settle(accept, id));

  return {
    list,
    mode,
    setMode: (next: SuggestionMode) => {
      output.mode.value = next;
    },
    /** Whether the page draws the suggestions: always but in Viewing, where
     *  it is a choice. */
    hidden: mode === "viewing" && !shown,
    shown,
    setShown: (next: boolean) => {
      output.shown.value = next;
    },
    /** Who is writing, and whether they may suggest here. */
    by,
    canSuggest,
    /** Whether they may accept and reject: whoever can edit. */
    canSettle: editable,
    chosen,
    /** Picks a suggestion or a comment, selecting its words. */
    choose: (id: string | null) => {
      output.chosen.value = id;
      if (id !== null) {
        editor.update(() =>
          $selectMarked((node) => $suggestionOf(node)?.id === id || $commentsOf(node).includes(id))
        );
      }
    },
    accept: (id: string) => settle(true, id),
    reject: (id: string) => settle(false, id),
    acceptAll: () => settle(true),
    rejectAll: () => settle(false),
    /** The words the text marks for a comment, whether or not the page shows
     *  their conversation. */
    commented,
    /** The conversations on words the page told the editor of. */
    wordComments,
    resolvedShown,
    /** The comment being started, until something is said in it. */
    drafting,
    /** Lets go of a comment nothing was said in. */
    discard: (id: string) => {
      editor.update(() => $removeComment(id));
      if (output.drafting.peek() === id) output.drafting.value = null;
    },
  };
}
