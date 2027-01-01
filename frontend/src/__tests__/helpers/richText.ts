import { act } from "@testing-library/react";
import {
  $getRoot,
  $getSelection,
  $isRangeSelection,
  KEY_DOWN_COMMAND,
  type LexicalEditor,
} from "lexical";

// Loaded ahead, so that no test waits for it where the app loads it on demand.
import "@/components/markdown/MentionEditor";

// jsdom lays nothing out, which Lexical asks of a range.
Range.prototype.getBoundingClientRect ??= () => new DOMRect();

/** The editor whose text `box` is. */
export const editorOf = (box: HTMLElement): LexicalEditor =>
  (box as HTMLElement & { __lexicalEditor: LexicalEditor }).__lexicalEditor;

/** Type `text` at the end of a rich text, or `over` all of it, which jsdom's
 *  own keys don't reach. */
export const typeRich = (box: HTMLElement, text: string, over = false) =>
  act(async () => {
    const editor = editorOf(box);
    box.tabIndex = -1;
    box.focus();
    editor.update(() => void (over ? $getRoot().select(0) : $getRoot().selectEnd()), {
      discrete: true,
    });
    for (const char of text) {
      editor.update(
        () => {
          const selection = $getSelection();
          if ($isRangeSelection(selection)) selection.insertText(char);
        },
        { discrete: true }
      );
    }
  });

/** Press a key in a rich text. */
export const pressRich = (box: HTMLElement, key: string, init: KeyboardEventInit = {}) => {
  const event = new KeyboardEvent("keydown", { key, cancelable: true, ...init });
  Object.defineProperty(event, "target", { value: box });
  return act(async () => void editorOf(box).dispatchCommand(KEY_DOWN_COMMAND, event));
};
