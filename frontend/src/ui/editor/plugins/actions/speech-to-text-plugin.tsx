import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { $findMatchingParent } from "@lexical/utils";
import type { ElementNode, LexicalEditor, LexicalNode, RangeSelection } from "lexical";
import {
  $getSelection,
  $isElementNode,
  $isRangeSelection,
  $isTextNode,
  REDO_COMMAND,
  UNDO_COMMAND,
} from "lexical";
import { useEffect } from "react";

import { useReport } from "@/ui/editor/editor-hooks/use-report";
import { CAN_USE_DOM } from "@/ui/editor/shared/can-use-dom";

const VOICE_COMMANDS: Readonly<
  Record<string, (arg0: { editor: LexicalEditor; selection: RangeSelection }) => void>
> = {
  "\n": ({ selection }) => {
    selection.insertParagraph();
  },
  redo: ({ editor }) => {
    editor.dispatchCommand(REDO_COMMAND, undefined);
  },
  undo: ({ editor }) => {
    editor.dispatchCommand(UNDO_COMMAND, undefined);
  },
};

/**
 * Gets text content before the cursor position within the current block element.
 * Traverses through previous siblings to collect all text, handling cases where
 * the cursor is after block elements like images or tables.
 */
function $getTextBeforeCursor(selection: RangeSelection): string {
  const anchorNode = selection.anchor.getNode();
  const anchorOffset = selection.anchor.offset;

  // Find the parent block element (paragraph, heading, list item, etc.)
  const blockParent = $findMatchingParent(
    anchorNode,
    (node): node is ElementNode => $isElementNode(node) && !node.isInline()
  );

  if (!blockParent) {
    // Fallback: just use current node's text
    if ($isTextNode(anchorNode)) {
      return anchorNode.getTextContent().slice(0, anchorOffset);
    }
    return "";
  }

  // Collect text from all nodes before the cursor within the block
  let textBefore = "";
  const collectText = (node: LexicalNode): boolean => {
    if (node === anchorNode) {
      // We've reached the anchor node - add text up to cursor position
      if ($isTextNode(node)) {
        textBefore += node.getTextContent().slice(0, anchorOffset);
      }
      return false; // Stop traversal
    }

    if ($isTextNode(node)) {
      textBefore += node.getTextContent();
    } else if ($isElementNode(node) && node.isInline()) {
      // For inline elements, recursively collect text from children
      for (const child of node.getChildren()) {
        if (!collectText(child)) return false;
      }
    }
    // Skip block elements (images, tables, etc.) - they don't contribute text
    return true; // Continue traversal
  };

  // Traverse children of the block parent
  for (const child of blockParent.getChildren()) {
    if (!collectText(child)) break;
  }

  return textBefore;
}

/**
 * Normalizes speech recognition transcript to handle browser differences:
 * - Chrome: doesn't add punctuation or capitalization
 * - Edge: adds punctuation but no spaces between pauses
 *
 * This function:
 * 1. Adds a leading space if needed (previous char isn't whitespace)
 * 2. Capitalizes first letter after sentence-ending punctuation or at start
 */
function normalizeTranscript(transcript: string, textBefore: string): string {
  let result = transcript;

  // Trim the transcript first
  result = result.trim();

  if (result.length === 0) {
    return result;
  }

  const lastChar = textBefore.slice(-1);
  const isStartOfDocument = textBefore.length === 0;
  const isAfterSentenceEnd = /[.!?]$/.test(textBefore.trimEnd());
  const isAfterNewline = lastChar === "\n" || isStartOfDocument;
  const needsSpace = lastChar !== "" && !/\s$/.test(textBefore);

  // Add leading space if previous character isn't whitespace
  if (needsSpace) {
    result = " " + result;
  }

  // Capitalize first letter if at start of document, after newline, or after sentence-ending punctuation
  if (isStartOfDocument || isAfterNewline || isAfterSentenceEnd) {
    // Find the first letter in the result (accounting for possible leading space)
    result = result.replace(/^(\s*)([a-z])/, (_, space, letter) => space + letter.toUpperCase());
  }

  return result;
}

export const SUPPORT_SPEECH_RECOGNITION: boolean =
  CAN_USE_DOM && ("SpeechRecognition" in window || "webkitSpeechRecognition" in window);

/** Types what is said at the caret for as long as it is mounted. */
function SpeechToTextPluginImpl() {
  const [editor] = useLexicalComposerContext();
  const report = useReport();

  useEffect(() => {
    // @ts-expect-error missing type
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    const recognition = new Recognition();
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.addEventListener("result", (event: typeof Recognition) => {
      const resultItem = event.results.item(event.resultIndex);
      const { transcript } = resultItem.item(0);
      report(transcript);

      if (!resultItem.isFinal) {
        return;
      }

      editor.update(() => {
        const selection = $getSelection();

        if ($isRangeSelection(selection)) {
          const command = VOICE_COMMANDS[transcript.toLowerCase().trim()];

          if (command) {
            command({
              editor,
              selection,
            });
          } else if (transcript.match(/\s*\n\s*/)) {
            selection.insertParagraph();
          } else {
            // Get text before cursor for normalization, traversing through the block element
            const textBefore = $getTextBeforeCursor(selection);
            const normalizedTranscript = normalizeTranscript(transcript, textBefore);
            selection.insertText(normalizedTranscript);
          }
        }
      });
    });
    recognition.start();
    return () => recognition.stop();
  }, [editor, report]);

  return null;
}

export const SpeechToTextPlugin = SUPPORT_SPEECH_RECOGNITION ? SpeechToTextPluginImpl : () => null;
