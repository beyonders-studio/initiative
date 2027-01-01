import { CodeNode } from "@lexical/code";
import { $create, type LexicalNode } from "lexical";

/**
 * A block the editor can't draw, such as a table, as the Markdown it is written
 * in. It is edited as code is, and written just as it stands, so a table whose
 * Markdown is changed is still a table.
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
