import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { useSignalValue } from "@lexical/react/useExtensionSignalValue";
import { useLexicalEditable } from "@lexical/react/useLexicalEditable";
import { $dfs, mergeRegister } from "@lexical/utils";
import { $getSelection, $isRangeSelection, type NodeKey } from "lexical";
import { useEffect, useMemo, useState } from "react";

import {
  $listSuggestions,
  $selectMarked,
  $settle,
  $suggestionIdsOf,
  type SuggestionSummary,
} from "./suggestion";
import {
  SHOW_CARD_COMMAND,
  type SuggestionMode,
  SuggestionsExtension,
  type WordComment,
} from "./suggestions-extension";
import {
  $commentsOf,
  $listCommentedWords,
  $removeComment,
  type CommentedWords,
} from "./word-comments";

/** A comment the page shows. */
export interface ShownComment {
  id: string;
  /** The words it is on, or was on (`key` is null) before they went. */
  words: string;
  key: NodeKey | null;
  /** Its conversation, unless nothing has been said in it yet. */
  comment?: WordComment;
}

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

  /** The comments shown, in the margin's order: the ones whose words went,
   *  then the text's. */
  const comments = useMemo((): ShownComment[] => {
    const marked = new Set(commented.map((each) => each.id));
    return [
      ...[...wordComments]
        .filter(([id]) => !marked.has(id))
        .map(([id, comment]) => ({ id, key: null, words: comment.quote, comment })),
      ...commented.map((each) => ({ ...each, comment: wordComments.get(each.id) })),
    ].filter(({ id, comment }) => (comment ? !comment.resolved || resolvedShown : id === drafting));
  }, [commented, wordComments, resolvedShown, drafting]);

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

  /** Picks a suggestion or a comment, selecting its words. */
  const choose = (id: string | null) => {
    output.chosen.value = id;
    if (id !== null) {
      editor.update(() =>
        $selectMarked(
          (node) => $suggestionIdsOf(node).includes(id) || $commentsOf(node).includes(id)
        )
      );
    }
  };
  /** Picks one from Review, away from its words and its card. */
  const reach = (id: string) => {
    choose(id);
    editor.dispatchCommand(SHOW_CARD_COMMAND, id);
  };
  /** The one of `entries` (in the text's order) after the one picked, or
   *  before it, going round; from the caret where none of them is picked. */
  const beside = <T extends { id: string; key: NodeKey | null }>(
    entries: readonly T[],
    forward: boolean
  ): T | undefined => {
    const at = entries.findIndex((each) => each.id === chosen);
    if (at >= 0) return entries[(at + (forward ? 1 : entries.length - 1)) % entries.length];
    const [place, caret] = editor.getEditorState().read(() => {
      const places = new Map($dfs().map(({ node }, index) => [node.getKey(), index]));
      const selection = $getSelection();
      const anchor = $isRangeSelection(selection) ? places.get(selection.anchor.key) : undefined;
      return [places, anchor ?? -1] as const;
    });
    const after = (each: T) => (each.key === null ? -1 : (place.get(each.key) ?? -1)) > caret;
    return forward
      ? (entries.find(after) ?? entries[0])
      : (entries.filter((each) => !after(each)).pop() ?? entries[entries.length - 1]);
  };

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
    choose,
    /** Picks the one of `entries` after the one picked, or before it. */
    step: (entries: readonly { id: string; key: NodeKey | null }[], forward: boolean) => {
      const next = beside(entries, forward);
      if (next) reach(next.id);
    },
    /** Accepts or rejects the suggestion picked, then picks the one after
     *  it, as Word does. */
    settlePicked: (accept: boolean) => {
      if (!list.some((each) => each.id === chosen) || chosen === null) return;
      const next = beside(list, true);
      settle(accept, chosen);
      if (next && next.id !== chosen) reach(next.id);
      else choose(null);
    },
    accept: (id: string) => settle(true, id),
    reject: (id: string) => settle(false, id),
    acceptAll: () => settle(true),
    rejectAll: () => settle(false),
    comments,
    /** The conversations on words the page told the editor of. */
    wordComments,
    resolvedShown,
    setResolvedShown: (next: boolean) => {
      output.resolvedShown.value = next;
    },
    /** The comment being started, until something is said in it. */
    drafting,
    /** Lets go of a comment nothing was said in. */
    discard: (id: string) => {
      editor.update(() => $removeComment(id));
      if (output.drafting.peek() === id) output.drafting.value = null;
    },
  };
}
