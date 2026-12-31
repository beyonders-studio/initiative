/**
 * Suggestions in the editor: how they are drawn, and, while suggesting, what
 * typing does.
 *
 * The extension's output is the editor's mode and who is writing, as signals
 * the page sets. Drawing reads each marked node's state onto its element, in
 * its suggester's colour. Suggesting takes every gesture that changes text
 * ahead of the editor's own handling and makes it a suggestion instead
 * (`suggestion.ts`), and turns away the rest. Viewing hides them.
 *
 * Comments on words are drawn here too (`word-comments.ts`): the words of
 * each conversation the page says is open, and no others.
 */

import { effect, signal } from "@lexical/extension";
import { TOGGLE_LINK_COMMAND } from "@lexical/link";
import {
  INSERT_CHECK_LIST_COMMAND,
  INSERT_ORDERED_LIST_COMMAND,
  INSERT_UNORDERED_LIST_COMMAND,
  REMOVE_LIST_COMMAND,
  UPDATE_LIST_START_COMMAND,
} from "@lexical/list";
import type { HeadingTagType } from "@lexical/rich-text";
import { $dfs, mergeRegister } from "@lexical/utils";
import {
  $getEditor,
  $getNodeByKey,
  $getSelection,
  $isElementNode,
  $isRangeSelection,
  $isTextNode,
  BEFORE_INPUT_COMMAND,
  COLLABORATION_TAG,
  COMMAND_PRIORITY_CRITICAL,
  COMMAND_PRIORITY_EDITOR,
  COMPOSITION_END_COMMAND,
  CONTROLLED_TEXT_INSERTION_COMMAND,
  CUT_COMMAND,
  createCommand,
  DELETE_CHARACTER_COMMAND,
  DELETE_LINE_COMMAND,
  DELETE_WORD_COMMAND,
  DRAGSTART_COMMAND,
  DROP_COMMAND,
  defineExtension,
  type EditorState,
  type ElementNode,
  FORMAT_ELEMENT_COMMAND,
  FORMAT_TEXT_COMMAND,
  INDENT_CONTENT_COMMAND,
  INSERT_LINE_BREAK_COMMAND,
  INSERT_PARAGRAPH_COMMAND,
  INSERT_TAB_COMMAND,
  KEY_BACKSPACE_COMMAND,
  KEY_DELETE_COMMAND,
  KEY_DOWN_COMMAND,
  KEY_ENTER_COMMAND,
  KEY_TAB_COMMAND,
  type LexicalCommand,
  type LexicalEditor,
  type LexicalNode,
  LineBreakNode,
  type NodeKey,
  OUTDENT_CONTENT_COMMAND,
  PASTE_COMMAND,
  SELECTION_INSERT_CLIPBOARD_NODES_COMMAND,
  TEXT_TYPE_TO_FORMAT,
  TextNode,
} from "lexical";

import {
  drawSpacingOn,
  ParagraphSpacingExtension,
} from "@/ui/editor/extensions/paragraph-spacing-extension";
import { TitleExtension } from "@/ui/editor/extensions/title-extension";
import { TEXT_BLOCKS } from "@/ui/editor/nodes/text-blocks";
import { getUserHue } from "@/ui/lib/userColor";

import {
  $lookOf,
  $restyleOf,
  type BlockLook,
  isListLook,
  type LookType,
  lookBefore,
  movesInLists,
  type Restyle,
} from "./block-look";
import {
  $clearSuggestion,
  $suggestBreak,
  $suggestComposed,
  $suggestDeletion,
  $suggestFormat,
  $suggestFormatting,
  $suggestionAtSelection,
  $suggestionIdsOf,
  $suggestionOf,
  $suggestLineBreak,
  $suggestRemovingSelection,
  $suggestText,
  SUGGESTED_FORMATS,
  SUGGESTED_STYLES,
  type SuggestionKind,
  styleChanges,
} from "./suggestion";
import {
  $clearComments,
  $commentOnSelection,
  $commentsAtSelection,
  $commentsOf,
} from "./word-comments";

/** What the editor does with what is typed into it, and whether it shows
 *  suggestions: Editing and Suggesting do, Viewing draws the document as it
 *  stands. */
export type SuggestionMode = "editing" | "suggesting" | "viewing";

const KINDS: readonly SuggestionKind[] = ["insert", "delete", "format", "split", "join"];

/** The class on the editor's root while suggestions are hidden. */
const HIDDEN = "suggestions-hidden";

/** A conversation on words, as the page tells the editor of it. */
export interface WordComment {
  /** The words as they were when it started, shown once they are gone. */
  quote: string;
  resolved: boolean;
  /** Whether it can be resolved or reopened now. */
  settles: boolean;
}

/** Change how the selection looks, with the edit that does it. Taken only
 *  while suggesting, which makes a suggestion of it: `$editFormatting`. */
const EDIT_FORMATTING_COMMAND: LexicalCommand<() => void> =
  createCommand("EDIT_FORMATTING_COMMAND");

/** Runs `edit`, which changes how the selected words or paragraphs look, as a
 *  suggestion while suggesting. Every such edit but one a command of
 *  Lexical's makes goes through here. */
export function $editFormatting(edit: () => void): void {
  if (!$getEditor().dispatchCommand(EDIT_FORMATTING_COMMAND, edit)) edit();
}

/** Show the card of the suggestion or comment with this id, where the page is
 *  too narrow to have it beside the text. */
export const SHOW_CARD_COMMAND: LexicalCommand<string> = createCommand("SHOW_CARD_COMMAND");

/** Comment on the selected words: marks them, and opens a card to write in. */
export const COMMENT_ON_SELECTION_COMMAND: LexicalCommand<void> = createCommand(
  "COMMENT_ON_SELECTION_COMMAND"
);

/** The classes the theme draws a text style with. */
function styleClasses(editor: LexicalEditor, type: LookType): string[] {
  const { heading, quote, paragraph, title, subtitle } = editor._config.theme;
  const classes =
    heading?.[type as HeadingTagType] ??
    { quote, paragraph, title: title as string, subtitle: subtitle as string }[type as "quote"];
  return classes?.split(" ") ?? [];
}

/** The blocks drawn in Viewing as they were, with the look each is drawn in. */
const drawnAsWas = new WeakMap<HTMLElement, BlockLook>();

/** Draws a block whose change of look is suggested as it was, or as it is
 *  again. One suggested into a list or out of one is another element, which
 *  cannot be drawn as what it was: it stays as suggested. */
function drawLook(
  editor: LexicalEditor,
  dom: HTMLElement,
  block: ElementNode,
  restyle: Restyle | null
) {
  const now = $lookOf(block);
  const before = restyle && lookBefore(now, restyle.was);
  const was = before && !movesInLists(now, before) ? before : null;
  if (was === null && !drawnAsWas.has(dom)) return;
  const look = was ?? now;
  dom.classList.remove(...styleClasses(editor, (drawnAsWas.get(dom) ?? now).type));
  dom.classList.remove(...styleClasses(editor, now.type));
  dom.classList.add(...styleClasses(editor, look.type));
  dom.style.textAlign = look.align ?? "";
  if (!isListLook(look)) {
    dom.style.paddingInlineStart = look.indent
      ? `calc(${look.indent} * var(--lexical-indent-base-value, 40px))`
      : "";
  }
  drawSpacingOn(dom, look);
  if (was) drawnAsWas.set(dom, was);
  else drawnAsWas.delete(dom);
}

/** Draws one node's suggestions, and the comments on it that are `shown`,
 *  onto its element: as it was, where the suggestions are `hidden`. */
function decorate(
  editor: LexicalEditor,
  node: LexicalNode,
  chosen: string | null,
  shown: (id: string) => boolean,
  hidden: boolean
) {
  const dom = editor.getElementByKey(node.getKey());
  if (dom === null) return;
  const comments = $commentsOf(node).filter(shown);
  dom.classList.toggle("word-comment", comments.length > 0);
  dom.classList.toggle("word-comment-chosen", chosen !== null && comments.includes(chosen));
  // The ones a tap on the words opens.
  if (comments.length > 0) dom.dataset.comment = comments.join(" ");
  else delete dom.dataset.comment;
  const suggestion = $suggestionOf(node);
  dom.classList.toggle("suggestion", suggestion !== null);
  for (const kind of KINDS) dom.classList.toggle(`suggestion-${kind}`, suggestion?.kind === kind);
  dom.classList.toggle("suggestion-chosen", suggestion !== null && suggestion.id === chosen);
  if (suggestion === null) {
    delete dom.dataset.suggestion;
    dom.style.removeProperty("--suggestion-hue");
  } else {
    dom.dataset.suggestion = suggestion.id;
    dom.style.setProperty("--suggestion-hue", String(getUserHue(suggestion.by)));
  }
  // The format the words had, for Viewing to draw them with.
  const was = suggestion?.was;
  for (const format of SUGGESTED_FORMATS) {
    if (was === undefined) delete dom.dataset[`was_${format}`];
    else dom.dataset[`was_${format}`] = was & TEXT_TYPE_TO_FORMAT[format] ? "on" : "off";
  }
  // And the style, for each part of it that changed.
  const restyled =
    $isTextNode(node) && suggestion?.wasStyle
      ? styleChanges(suggestion.wasStyle, node.getStyle())
      : [];
  for (const style of SUGGESTED_STYLES) {
    const change = restyled.find((each) => each.style === style);
    dom.toggleAttribute(`data-was_${style}`, change !== undefined);
    if (change?.was) dom.style.setProperty(`--was-${style}`, change.was);
    else dom.style.removeProperty(`--was-${style}`);
  }
  if ($isElementNode(node)) {
    const restyle = $restyleOf(node);
    dom.classList.toggle("restyled", restyle !== null);
    dom.classList.toggle("restyled-chosen", restyle !== null && restyle.id === chosen);
    if (restyle === null) dom.style.removeProperty("--restyle-hue");
    else {
      dom.style.setProperty("--restyle-hue", String(getUserHue(restyle.by)));
      dom.dataset.suggestion ??= restyle.id;
    }
    drawLook(editor, dom, node, hidden ? restyle : null);
    // The break after this block is drawn at its end, in the colour of
    // whoever suggested it.
    const next = node.getNextSibling();
    const after = next === null ? null : $suggestionOf(next);
    const breaks = after?.kind === "split" || after?.kind === "join" ? after : null;
    if (breaks === null) {
      delete dom.dataset.suggestionBreak;
      dom.style.removeProperty("--suggestion-break-hue");
    } else {
      dom.dataset.suggestionBreak = breaks.kind;
      dom.style.setProperty("--suggestion-break-hue", String(getUserHue(breaks.by)));
    }
  }
}

/** Commands that change the document in ways a suggestion cannot carry,
 *  turned away while suggesting. */
const REFUSED: readonly LexicalCommand<unknown>[] = [
  INSERT_TAB_COMMAND,
  SELECTION_INSERT_CLIPBOARD_NODES_COMMAND,
  TOGGLE_LINK_COMMAND,
] as LexicalCommand<unknown>[];

/** Commands that change how paragraphs look, each made a suggestion of. */
const RESTYLING: readonly LexicalCommand<unknown>[] = [
  FORMAT_ELEMENT_COMMAND,
  INDENT_CONTENT_COMMAND,
  OUTDENT_CONTENT_COMMAND,
  INSERT_CHECK_LIST_COMMAND,
  INSERT_ORDERED_LIST_COMMAND,
  INSERT_UNORDERED_LIST_COMMAND,
  REMOVE_LIST_COMMAND,
  UPDATE_LIST_START_COMMAND,
] as LexicalCommand<unknown>[];

/** Takes every gesture that changes text and makes it a suggestion by `by`. */
function registerSuggesting(editor: LexicalEditor, by: number) {
  const critical = <P>(command: LexicalCommand<P>, handle: (payload: P) => boolean) =>
    editor.registerCommand(command, handle, COMMAND_PRIORITY_CRITICAL);
  const prevented = (event: Event | null | undefined, act: () => void) => {
    event?.preventDefault();
    act();
    return true;
  };
  // The command goes round again to whatever it is that does it.
  let restyling = false;
  const restyle = (command: LexicalCommand<unknown>) =>
    critical(command, (payload) => {
      if (restyling) return false;
      return prevented(null, () =>
        $suggestFormatting(by, () => {
          restyling = true;
          try {
            editor.dispatchCommand(command, payload);
          } finally {
            restyling = false;
          }
        })
      );
    });
  return mergeRegister(
    critical(BEFORE_INPUT_COMMAND, (event) => {
      // Typing, which the editor would otherwise leave to the browser.
      if (event.inputType === "insertText" && event.data && event.data !== "\n") {
        return prevented(event, () => $suggestText(event.data as string, by));
      }
      // A spelling correction: its words in place of the ones it names.
      if (event.inputType === "insertReplacementText") {
        const text = event.dataTransfer?.getData("text/plain") ?? event.data;
        if (!text) return false;
        return prevented(event, () => {
          const [range] = event.getTargetRanges();
          const selection = $getSelection();
          if (range && $isRangeSelection(selection)) selection.applyDOMRange(range);
          $suggestText(text, by);
        });
      }
      return false;
    }),
    critical(CONTROLLED_TEXT_INSERTION_COMMAND, (payload) => {
      const text =
        typeof payload === "string"
          ? payload
          : (payload.dataTransfer?.getData("text/plain") ?? payload.data ?? "");
      $suggestText(text, by);
      return true;
    }),
    critical(KEY_BACKSPACE_COMMAND, (event) =>
      prevented(event, () => $suggestDeletion(by, true, "character"))
    ),
    critical(KEY_DELETE_COMMAND, (event) =>
      prevented(event, () => $suggestDeletion(by, false, "character"))
    ),
    critical(DELETE_CHARACTER_COMMAND, (isBackward) =>
      prevented(null, () => $suggestDeletion(by, isBackward, "character"))
    ),
    critical(DELETE_WORD_COMMAND, (isBackward) =>
      prevented(null, () => $suggestDeletion(by, isBackward, "word"))
    ),
    critical(DELETE_LINE_COMMAND, (isBackward) =>
      prevented(null, () => $suggestDeletion(by, isBackward, "lineboundary"))
    ),
    critical(KEY_ENTER_COMMAND, (event) =>
      prevented(event, () => (event?.shiftKey ? $suggestLineBreak(by) : $suggestBreak(by)))
    ),
    critical(INSERT_PARAGRAPH_COMMAND, () => prevented(null, () => $suggestBreak(by))),
    critical(INSERT_LINE_BREAK_COMMAND, () => prevented(null, () => $suggestLineBreak(by))),
    critical(PASTE_COMMAND, (event) => {
      const data = "clipboardData" in event ? event.clipboardData : null;
      const text = data?.getData("text/plain") ?? "";
      return prevented(event, () => $suggestText(text, by));
    }),
    critical(CUT_COMMAND, (event) => {
      // A cut from the keyboard arrives again as the browser's own cut event,
      // which carries the clipboard.
      if (!(event instanceof ClipboardEvent) || event.clipboardData === null) return true;
      const selection = $getSelection();
      event.clipboardData.setData("text/plain", selection?.getTextContent() ?? "");
      return prevented(event, () => $suggestRemovingSelection(by));
    }),
    critical(COMPOSITION_END_COMMAND, (event) => {
      // The editor writes what a keyboard composed once this has run.
      const text = event.data;
      if (text) setTimeout(() => editor.update(() => $suggestComposed(text, by)));
      return false;
    }),
    critical(FORMAT_TEXT_COMMAND, (format) =>
      SUGGESTED_FORMATS.some((each) => each === format) ? $suggestFormat(by, format) : true
    ),
    critical(EDIT_FORMATTING_COMMAND, (edit) =>
      prevented(null, () => $suggestFormatting(by, edit))
    ),
    ...RESTYLING.map(restyle),
    critical(KEY_TAB_COMMAND, (event) => prevented(event, () => {})),
    critical(DROP_COMMAND, (event) => prevented(event, () => {})),
    critical(DRAGSTART_COMMAND, (event) => prevented(event, () => {})),
    ...REFUSED.map((command) => critical(command, () => true))
  );
}

/** Clears the suggestions and the comments from what is pasted: a copy of
 *  marked words pastes as the words. */
function $clearSuggestions(nodes: LexicalNode[]) {
  for (const node of nodes) {
    $clearSuggestion(node);
    $clearComments(node);
    if ($isElementNode(node)) $clearSuggestions(node.getChildren());
  }
}

export const SuggestionsExtension = defineExtension({
  name: "@initiative/suggestions",
  // It listens to every block a break can come before, Title and Subtitle
  // among them.
  dependencies: [TitleExtension, ParagraphSpacingExtension],
  build: () => ({
    mode: signal<SuggestionMode>("editing"),
    /** Who is writing, by user id: what they suggest is theirs. */
    by: signal<number | null>(null),
    /** Whether they may suggest here: an editor, in the live document. */
    canSuggest: signal(false),
    /** The suggestion picked on the page, drawn stronger. */
    chosen: signal<string | null>(null),
    /** Whether Viewing shows the suggestions, which it starts without. The
     *  other modes always show them: they are what is being edited. */
    shown: signal(false),
    /** The conversations on words, by the id the words carry: the page's to
     *  set. Words are drawn only for the ones here. */
    wordComments: signal<ReadonlyMap<string, WordComment>>(new Map()),
    /** Whether resolved conversations are drawn too. */
    resolvedShown: signal(false),
    /** The conversation being started: words marked, nothing said yet. */
    drafting: signal<string | null>(null),
  }),
  register: (editor, _config, state) => {
    const { mode, by, canSuggest, chosen, shown, wordComments, resolvedShown, drafting } =
      state.getOutput();
    /** Whether a conversation's words are drawn: an open one, a resolved one
     *  while those are asked for, and the one being started. */
    const commentShown = (id: string) => {
      const comment = wordComments.peek().get(id);
      return comment ? !comment.resolved || resolvedShown.peek() : id === drafting.peek();
    };
    const isHidden = () => mode.peek() === "viewing" && !shown.peek();
    const decorateAll = (keys: Iterable<NodeKey>) =>
      editor.getEditorState().read(() => {
        const picked = chosen.peek();
        for (const key of keys) {
          const node = $getNodeByKey(key);
          if (node !== null) decorate(editor, node, picked, commentShown, isHidden());
        }
      });
    const onMutation = (
      mutations: Map<NodeKey, string>,
      { prevEditorState }: { prevEditorState: EditorState }
    ) => {
      const keys = new Set<NodeKey>();
      for (const [key, mutation] of mutations) {
        // A block's break is drawn at the end of the one before it.
        const previous = (from: EditorState) =>
          from.read(() => $getNodeByKey(key)?.getPreviousSibling()?.getKey());
        const before = previous(
          mutation === "destroyed" ? prevEditorState : editor.getEditorState()
        );
        if (before) keys.add(before);
        if (mutation !== "destroyed") keys.add(key);
      }
      decorateAll(keys);
    };
    return mergeRegister(
      ...[TextNode, LineBreakNode, ...TEXT_BLOCKS].map((klass) =>
        editor.registerMutationListener(klass, onMutation, { skipInitialization: false })
      ),
      // The suggestion or the comment the caret is in is the one picked, as
      // it moves.
      editor.registerUpdateListener(({ editorState, tags }) => {
        if (tags.has(COLLABORATION_TAG)) return;
        const here = editorState.read(() => {
          const suggestion = $suggestionAtSelection();
          const comments = $commentsAtSelection().filter(commentShown);
          // Words can hold several: the one picked stays picked on them.
          const picked = chosen.peek();
          if (picked !== null && (picked === suggestion || comments.includes(picked))) {
            return picked;
          }
          return suggestion ?? comments.pop() ?? null;
        });
        if (here !== chosen.peek()) chosen.value = here;
      }),
      editor.registerCommand(
        COMMENT_ON_SELECTION_COMMAND,
        () => {
          if (!canSuggest.peek() || mode.peek() === "viewing") return false;
          // An earlier one nothing was said in keeps its marks, which draw
          // nothing: it may be on its way to being saved.
          const id = crypto.randomUUID();
          if (!$commentOnSelection(id)) return false;
          drafting.value = id;
          chosen.value = id;
          return true;
        },
        COMMAND_PRIORITY_EDITOR
      ),
      // Ctrl+Alt+M, as Word has it.
      editor.registerCommand(
        KEY_DOWN_COMMAND,
        (event) => {
          if (event.code !== "KeyM" || !event.altKey || !(event.ctrlKey || event.metaKey)) {
            return false;
          }
          event.preventDefault();
          return editor.dispatchCommand(COMMENT_ON_SELECTION_COMMAND, undefined);
        },
        COMMAND_PRIORITY_EDITOR
      ),
      // Pasted words arrive as written: a suggestion is never copied.
      editor.registerCommand(
        SELECTION_INSERT_CLIPBOARD_NODES_COMMAND,
        ({ nodes }) => {
          $clearSuggestions(nodes);
          return false;
        },
        COMMAND_PRIORITY_CRITICAL
      ),
      effect(() => {
        const writer = by.value;
        return mode.value === "suggesting" && writer !== null
          ? registerSuggesting(editor, writer)
          : undefined;
      }),
      effect(() => {
        const hidden = mode.value === "viewing" && !shown.value;
        return editor.registerRootListener((root, previous) => {
          previous?.classList.remove(HIDDEN);
          root?.classList.toggle(HIDDEN, hidden);
        });
      }),
      effect(() => {
        const picked = chosen.value;
        // Read so a conversation opened, resolved or started draws again.
        void [wordComments.value, resolvedShown.value, drafting.value];
        const hidden = mode.value === "viewing" && !shown.value;
        editor.getEditorState().read(() => {
          for (const { node } of $dfs()) {
            if ($suggestionIdsOf(node).length > 0 || $commentsOf(node).length > 0) {
              decorate(editor, node, picked, commentShown, hidden);
            }
          }
        });
      })
    );
  },
});
