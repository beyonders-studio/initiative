/**
 * Comments on words: the ids of the conversations a run of words has, kept as
 * state on the words beside the suggestion they can carry, so they move with
 * the words as people type and travel as a suggestion does.
 *
 * The text holds only the ids. Who said what, and whether it is resolved, is
 * the host's to keep, so resolving a conversation never edits the document.
 */

import { $dfs } from "@lexical/utils";
import {
  $getSelection,
  $getState,
  $isRangeSelection,
  $setState,
  createState,
  type LexicalNode,
  type NodeKey,
} from "lexical";

import { $isWords } from "./suggestion";

const NONE: readonly string[] = [];

/** The state the ids are kept in. Two runs of words merge only where they
 *  hold the same ones. */
export const commentsState = createState("comments", {
  parse: (value): readonly string[] => {
    const ids = Array.isArray(value) ? value.filter((id) => typeof id === "string") : NONE;
    return ids.length > 0 ? ids : NONE;
  },
  isEqual: (a, b) => a.length === b.length && a.every((id, index) => id === b[index]),
});

export const $commentsOf = (node: LexicalNode): readonly string[] => $getState(node, commentsState);

const $setComments = (node: LexicalNode, ids: readonly string[]) =>
  $setState(node, commentsState, ids.length > 0 ? ids : NONE);

/** Takes every comment off a node: what is pasted arrives without them. */
export const $clearComments = (node: LexicalNode) => {
  if ($commentsOf(node).length > 0) $setComments(node, NONE);
};

/** Marks the selected words as what conversation `id` is about, and leaves
 *  them selected. False where the selection holds no words. */
export function $commentOnSelection(id: string): boolean {
  const selection = $getSelection();
  if (!$isRangeSelection(selection) || selection.isCollapsed()) return false;
  const words = selection.extract().filter($isWords);
  const first = words[0];
  const last = words[words.length - 1];
  if (first === undefined || last === undefined) return false;
  for (const node of words) $setComments(node, [...$commentsOf(node), id]);
  first.select(0, 0).focus.set(last.getKey(), last.getTextContentSize(), "text");
  return true;
}

/** Takes conversation `id` off its words. */
export function $removeComment(id: string): void {
  for (const { node } of $dfs()) {
    const ids = $commentsOf(node);
    if (ids.includes(id)) {
      $setComments(
        node,
        ids.filter((each) => each !== id)
      );
    }
  }
}

/** The words one conversation is about. */
export interface CommentedWords {
  id: string;
  words: string;
  /** Its first run of words: where its card sits. */
  key: NodeKey;
}

/** Every conversation the text marks, with its words. */
export function $listCommentedWords(): CommentedWords[] {
  const found = new Map<string, CommentedWords & { block: NodeKey | undefined }>();
  for (const { node } of $dfs()) {
    for (const id of $commentsOf(node)) {
      const block = node.getParent()?.getKey();
      const entry = found.get(id);
      if (entry === undefined) {
        found.set(id, { id, words: node.getTextContent(), key: node.getKey(), block });
      } else {
        // Words from another paragraph read apart from the ones before.
        entry.words += (entry.block === block ? "" : " ") + node.getTextContent();
        entry.block = block;
      }
    }
  }
  return [...found.values()].map(({ id, words, key }) => ({ id, words, key }));
}

/** The conversation, of those `shown`, on the words the caret is in. */
export function $commentAtSelection(shown: (id: string) => boolean): string | null {
  const selection = $getSelection();
  if (!$isRangeSelection(selection)) return null;
  return $commentsOf(selection.anchor.getNode()).filter(shown).pop() ?? null;
}
