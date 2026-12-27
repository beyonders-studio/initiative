import {
  $create,
  $createParagraphNode,
  $getNearestNodeFromDOMNode,
  $getSelection,
  $getSelectionSlotFrame,
  $getSlot,
  $getSlotFrame,
  $getSlotHost,
  $insertNodes,
  $setSlot,
  CLICK_COMMAND,
  COMMAND_PRIORITY_EDITOR,
  COMMAND_PRIORITY_LOW,
  createCommand,
  DecoratorNode,
  type DOMExportOutput,
  defineExtension,
  ElementNode,
  KEY_ESCAPE_COMMAND,
  type LexicalCommand,
  type LexicalEditor,
  type LexicalNode,
  mergeRegister,
} from "lexical";

import {
  $headerFooterOf,
  $selectedHeaderFooter,
  HeaderFooterExtension,
} from "@/ui/editor/extensions/header-footer-extension";

/** The words of a footnote. */
export class FootnoteTextNode extends ElementNode {
  $config() {
    return this.config("footnotetext", { extends: ElementNode });
  }

  createDOM(): HTMLElement {
    const element = document.createElement("div");
    element.dataset.footnoteText = "";
    return element;
  }

  updateDOM(): false {
    return false;
  }

  isShadowRoot(): true {
    return true;
  }

  canBeEmpty(): false {
    return false;
  }
}

/**
 * A footnote: its number in the text, which holds its words in a slot, so they
 * are copied, moved, deleted and written together live with it. The number is
 * drawn, as footnotes count in the order they come in (`editor-theme.css`), and
 * the layout puts the words at the foot of the page (`page-flow.ts`).
 */
export class FootnoteNode extends DecoratorNode<null> {
  $config() {
    return this.config("footnote", { extends: DecoratorNode, slots: ["note"] });
  }

  createDOM(): HTMLElement {
    const element = document.createElement("span");
    element.dataset.footnote = "";
    return element;
  }

  updateDOM(): false {
    return false;
  }

  /** Copied elsewhere, its number: the words are only for this editor. */
  exportDOM(editor: LexicalEditor): DOMExportOutput {
    const element = document.createElement("sup");
    const drawn = editor.getRootElement()?.querySelectorAll("[data-footnote]") ?? [];
    const at = [...drawn].findIndex((each) => each === editor.getElementByKey(this.getKey()));
    element.textContent = at < 0 ? "" : String(at + 1);
    return { element };
  }

  /** Its words are not the text's: a heading's in the outline, say. */
  getTextContent(): string {
    return "";
  }

  isInline(): true {
    return true;
  }

  isKeyboardSelectable(): false {
    return false;
  }

  decorate(): null {
    return null;
  }
}

export const $isFootnoteNode = (node: LexicalNode | null | undefined): node is FootnoteNode =>
  node instanceof FootnoteNode;

/** What a footnote's words are in. */
export const $noteOf = (node: FootnoteNode): FootnoteTextNode | null => {
  const note = $getSlot(node, "note");
  return note instanceof FootnoteTextNode ? note : null;
};

export function $createFootnoteNode(
  text = $create(FootnoteTextNode).append($createParagraphNode())
): FootnoteNode {
  return $setSlot($create(FootnoteNode), "note", text);
}

/** Whether a footnote can go in at the caret: as in Word, not in a header, a
 *  footer or another footnote. */
export const $takesFootnote = (): boolean => {
  const selection = $getSelection();
  return !$selectedHeaderFooter() && !$getSelectionSlotFrame(selection);
};

/** Put a footnote in at the caret, and write in it. */
export const INSERT_FOOTNOTE_COMMAND: LexicalCommand<void> =
  createCommand("INSERT_FOOTNOTE_COMMAND");

export const FootnoteExtension = defineExtension({
  name: "@initiative/footnote",
  nodes: [FootnoteNode, FootnoteTextNode],
  dependencies: [HeaderFooterExtension],
  // Lexical hides a slot until it is told where it shows.
  init: (config) => {
    config.dom = {
      ...config.dom,
      $getSlotTargetElement: (node, _name, element) => ($isFootnoteNode(node) ? element : null),
    };
  },
  register: (editor) =>
    mergeRegister(
      // One pasted where none can be.
      editor.registerNodeTransform(FootnoteNode, (node) => {
        if ($headerFooterOf(node) || $getSlotFrame(node)) node.remove();
      }),
      editor.registerCommand(
        INSERT_FOOTNOTE_COMMAND,
        () => {
          if (!$takesFootnote()) return false;
          const node = $createFootnoteNode();
          $insertNodes([node]);
          $noteOf(node)?.selectStart();
          return true;
        },
        COMMAND_PRIORITY_EDITOR
      ),
      // To its words from its number, and back.
      editor.registerCommand(
        CLICK_COMMAND,
        ({ target }) => {
          if (!(target instanceof HTMLElement) || target.dataset.footnote === undefined) {
            return false;
          }
          (target.firstElementChild ?? target).scrollIntoView({ block: "nearest" });
          const node = $getNearestNodeFromDOMNode(target);
          if ($isFootnoteNode(node) && editor.isEditable()) $noteOf(node)?.selectEnd();
          return true;
        },
        COMMAND_PRIORITY_LOW
      ),
      editor.registerCommand(
        KEY_ESCAPE_COMMAND,
        () => {
          const frame = $getSelectionSlotFrame($getSelection());
          const node = frame && $getSlotHost(frame);
          if (!$isFootnoteNode(node)) return false;
          node.selectNext(0, 0);
          return true;
        },
        COMMAND_PRIORITY_LOW
      )
    ),
});
