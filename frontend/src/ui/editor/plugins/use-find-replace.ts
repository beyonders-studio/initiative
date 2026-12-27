import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { useExtensionSignalValue } from "@lexical/react/useExtensionSignalValue";
import { createDOMRange } from "@lexical/selection";
import { $dfsIterator, mergeRegister } from "@lexical/utils";
import {
  $createPoint,
  $createRangeSelection,
  $getNodeByKey,
  $getSelection,
  $isElementNode,
  $isRangeSelection,
  $isTextNode,
  $setSelection,
  CONTROLLED_TEXT_INSERTION_COMMAND,
  DELETE_CHARACTER_COMMAND,
  type EditorState,
  type LexicalEditor,
  type NodeKey,
  SKIP_DOM_SELECTION_TAG,
  SKIP_SCROLL_INTO_VIEW_TAG,
  type TextNode,
} from "lexical";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { $bodyBlocks } from "@/ui/editor/extensions/header-footer-extension";
import { $suggestionOf, type SuggestionKind } from "@/ui/editor/suggestions/suggestion";
import { SuggestionsExtension } from "@/ui/editor/suggestions/suggestions-extension";
import type { Find } from "@/ui/find-bar";
import { host } from "@/ui/host";
import { occurrences } from "@/ui/lib/find";

/** One place the query occurs: from a point in one text node to a point in
 *  the same node or a later one of its block. */
interface TextMatch {
  startKey: NodeKey;
  startOffset: number;
  endKey: NodeKey;
  endOffset: number;
}

/** The highlights the matches are drawn with, styled in `editor-theme.css`. */
const MATCHES = "editor-find";
const CURRENT = "editor-find-current";

/** What the find does to the selection stays out of the page's own: the
 *  query field keeps focus, and the find scrolls on its own terms. */
const FIND_TAGS = [SKIP_DOM_SELECTION_TAG, SKIP_SCROLL_INTO_VIEW_TAG];

/**
 * Every match in the document, in reading order. A match runs across
 * formatting and links inside a block, never past anything that is not text
 * (a line break, a chip, the block's end), and never through a token (an
 * emoji) or words of the suggestion kind `gone`: what the page leaves out.
 */
function $findAll(query: string, matchCase: boolean, gone: SuggestionKind): TextMatch[] {
  const found: TextMatch[] = [];
  let run: TextNode[] = [];
  const flush = () => {
    let text = "";
    const ends = run.map((node) => (text += node.getTextContent()).length);
    const at = (offset: number, start: boolean) => {
      const i = ends.findIndex((end) => (start ? offset < end : offset <= end));
      return [run[i].getKey(), offset - (ends[i] - run[i].getTextContentSize())] as const;
    };
    for (const [from, to] of occurrences(text, query, matchCase)) {
      const [startKey, startOffset] = at(from, true);
      const [endKey, endOffset] = at(to, false);
      found.push({ startKey, startOffset, endKey, endOffset });
    }
    run = [];
  };
  // In the text: a header's words are seen only while it is written in.
  const nodes = $bodyBlocks().flatMap((block) => [...$dfsIterator(block)]);
  for (const { node } of nodes) {
    if (
      $isTextNode(node) &&
      !node.isToken() &&
      !node.isSegmented() &&
      $suggestionOf(node)?.kind !== gone
    ) {
      run.push(node);
    } else if (!($isElementNode(node) && node.isInline())) {
      flush();
    }
  }
  flush();
  return found;
}

/** Whether the selection is exactly this match. */
function $isSelected(match: TextMatch): boolean {
  const selection = $getSelection();
  if (!$isRangeSelection(selection)) return false;
  const [start, end] = selection.isBackward()
    ? [selection.focus, selection.anchor]
    : [selection.anchor, selection.focus];
  return (
    start.key === match.startKey &&
    start.offset === match.startOffset &&
    end.key === match.endKey &&
    end.offset === match.endOffset
  );
}

/** The match to go to: from the selected one, `delta` on, wrapping at the
 *  ends; from anywhere else, the first one at or after the caret (or the
 *  last before it, going back). */
function $matchFrom(matches: TextMatch[], delta: -1 | 0 | 1): TextMatch | undefined {
  const count = matches.length;
  if (count === 0) return undefined;
  const on = matches.findIndex($isSelected);
  if (on >= 0) return matches[(on + delta + count) % count];
  const selection = $getSelection();
  const caret = $isRangeSelection(selection)
    ? selection.isBackward()
      ? selection.focus
      : selection.anchor
    : null;
  const after = caret
    ? matches.findIndex((m) => !$createPoint(m.startKey, m.startOffset, "text").isBefore(caret))
    : 0;
  const next = after < 0 ? count : after;
  return matches[(delta < 0 ? next - 1 + count : next) % count];
}

function $select(match: TextMatch | undefined) {
  if (!match) return;
  const selection = $createRangeSelection();
  selection.anchor.set(match.startKey, match.startOffset, "text");
  selection.focus.set(match.endKey, match.endOffset, "text");
  $setSelection(selection);
}

/** Writes `text` over the selection through the editor's own commands, so
 *  that while suggesting it is suggested. */
function $replaceSelection(editor: LexicalEditor, text: string) {
  if (text) editor.dispatchCommand(CONTROLLED_TEXT_INSERTION_COMMAND, text);
  else editor.dispatchCommand(DELETE_CHARACTER_COMMAND, false);
}

/** Draws the matches and the one selected, where the browser can draw
 *  highlights; elsewhere the count still says where the find is. */
function paint(editor: LexicalEditor, matches: TextMatch[], current: number) {
  if (typeof CSS === "undefined" || !CSS.highlights) return;
  const ranges = matches.map((m) => {
    const start = $getNodeByKey(m.startKey);
    const end = $getNodeByKey(m.endKey);
    return start && end ? createDOMRange(editor, start, m.startOffset, end, m.endOffset) : null;
  });
  const on = ranges[current];
  CSS.highlights.set(
    MATCHES,
    new Highlight(...ranges.filter((range): range is Range => range !== null && range !== on))
  );
  CSS.highlights.set(CURRENT, on ? new Highlight(on) : new Highlight());
}

function unpaint() {
  if (typeof CSS === "undefined" || !CSS.highlights) return;
  CSS.highlights.delete(MATCHES);
  CSS.highlights.delete(CURRENT);
}

/**
 * Find and replace in the document. The match the find is on is the selection,
 * as in a word processor: leaving the find leaves it selected, and Replace
 * writes over it.
 *
 * The matches are painted over the text, never marked in the document, so
 * nobody else editing it sees them. With nothing to look for it does nothing.
 */
export function useFindReplace(): Find {
  const { t } = useTranslation(["editor", "ui"]);
  const [editor] = useLexicalComposerContext();
  const [query, setQuery] = useState("");
  const [replacement, setReplacement] = useState("");
  const [replacing, setReplacing] = useState(false);
  const [asked, setAsked] = useState(0);
  const [matchCase, setMatchCase] = useState(false);
  const [found, setFound] = useState({ count: 0, current: -1 });
  // Viewing without the suggestions reads the document as it stands, its
  // suggested words hidden; otherwise words suggested for deletion are on
  // their way out, and replacing them again would suggest nothing.
  const mode = useExtensionSignalValue(SuggestionsExtension, "mode");
  const shown = useExtensionSignalValue(SuggestionsExtension, "shown");
  const gone: SuggestionKind = mode === "viewing" && !shown ? "insert" : "delete";

  /** Goes to a match, and brings it into view. */
  const go = (pick: (matches: TextMatch[]) => TextMatch | undefined, write?: () => void) => {
    let key: NodeKey | undefined;
    editor.update(
      () => {
        write?.();
        const match = pick($findAll(query, matchCase, gone));
        $select(match);
        key = match?.startKey;
      },
      {
        tag: FIND_TAGS,
        onUpdate: () => {
          if (key) editor.getElementByKey(key)?.scrollIntoView({ block: "center" });
        },
      }
    );
  };

  // Painted again after every change, a collaborator's included, and while
  // typing the query, on to the first match from the caret.
  // biome-ignore lint/correctness/useExhaustiveDependencies: `go` reads the query, case and `gone` it is run with
  useEffect(() => {
    if (!query) return;
    const show = (state: EditorState) =>
      state.read(
        () => {
          const matches = $findAll(query, matchCase, gone);
          const current = matches.findIndex($isSelected);
          paint(editor, matches, current);
          const count = matches.length;
          setFound((was) =>
            was.count === count && was.current === current ? was : { count, current }
          );
        },
        { editor }
      );
    show(editor.getEditorState());
    const stop = editor.registerUpdateListener(({ editorState }) => show(editorState));
    go((matches) => $matchFrom(matches, 0));
    return mergeRegister(stop, unpaint, () => setFound({ count: 0, current: -1 }));
  }, [editor, query, matchCase, gone]);

  const replace = () =>
    go(
      (matches) => $matchFrom(matches, 0),
      () => {
        const on = $findAll(query, matchCase, gone).find($isSelected);
        if (on) $replaceSelection(editor, replacement);
      }
    );

  const replaceAll = () => {
    let count = 0;
    editor.update(
      () => {
        // From the last back, so each match's place is still where it was
        // found when its turn comes.
        for (const match of $findAll(query, matchCase, gone).reverse()) {
          $select(match);
          $replaceSelection(editor, replacement);
          // Still selected: nothing took it, as code takes no suggestion.
          if (!$isSelected(match)) count += 1;
        }
      },
      {
        tag: FIND_TAGS,
        onUpdate: () => {
          if (count > 0) host.toast.success(t("menus.replaced", { count }));
        },
      }
    );
  };

  return {
    query,
    setQuery,
    replacement,
    setReplacement,
    toggles: [
      {
        id: "matchCase",
        label: t("ui:find.matchCase"),
        checked: matchCase,
        onCheckedChange: setMatchCase,
      },
    ],
    matchCount: found.count,
    matchIndex: found.current + 1,
    step: (delta) => go((matches) => $matchFrom(matches, delta)),
    replace,
    replaceAll,
    replacing,
    setReplacing,
    focusKey: asked,
    ask: () => setAsked((times) => times + 1),
  };
}
