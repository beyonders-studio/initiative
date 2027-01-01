import { CodeNode } from "@lexical/code";
import { $create, $getRoot, type LexicalNode } from "lexical";

/**
 * A block the editor can't draw, such as HTML, as the Markdown it is written
 * in. It is edited as code is, and written just as it stands, so that what it
 * is stays so when its Markdown is changed.
 */
export class SourceNode extends CodeNode {
  $config() {
    return this.config("rich-text-source", { extends: CodeNode });
  }

  static clone(node: SourceNode): SourceNode {
    return new SourceNode(node.__language, node.__key);
  }
}

export const $createSourceNode = () => $create(SourceNode);

export const $isSourceNode = (node: LexicalNode | null | undefined): node is SourceNode =>
  node instanceof SourceNode;

/** The whole text as its Markdown, in the Markdown view: the one block there. */
export class MarkdownNode extends CodeNode {
  $config() {
    return this.config("rich-text-markdown", { extends: CodeNode });
  }

  static clone(node: MarkdownNode): MarkdownNode {
    return new MarkdownNode(node.__language, node.__key);
  }

  createDOM(): HTMLElement {
    const element = document.createElement("div");
    element.className = "whitespace-pre-wrap font-mono";
    return element;
  }

  updateDOM() {
    return false;
  }

  /** Backspace at its start has nothing to make of it. */
  collapseAtStart() {
    return true;
  }
}

export const $createMarkdownNode = () => $create(MarkdownNode);

export const $isMarkdownNode = (node: LexicalNode | null | undefined): node is MarkdownNode =>
  node instanceof MarkdownNode;

/** What the text is written in while it is its Markdown; null while it isn't. */
export const $markdownNode = (): MarkdownNode | null => {
  const first = $getRoot().getFirstChild();
  return $isMarkdownNode(first) ? first : null;
};
