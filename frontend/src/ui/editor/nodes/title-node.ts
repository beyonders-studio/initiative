import { $isAtEndOfNode, $isAtStartOfNode, addClassNamesToElement } from "@lexical/utils";
import {
  $applyNodeReplacement,
  $copyNode,
  $createParagraphNode,
  type EditorConfig,
  ElementNode,
  type LexicalNode,
  type RangeSelection,
} from "lexical";

/**
 * What a Title and a Subtitle share: a line of words in a text style that
 * Lexical's heading, which holds only h1–h6, has no tag for.
 *
 * It keeps only its type. Its look is the editor theme's class of the same
 * name, drawn in the file's theme, so a change of theme restyles it. It acts
 * as a heading does: Enter at its end goes on in Normal text, and Backspace
 * at the start of the document turns it into Normal text.
 */
export class TitleOrSubtitleNode extends ElementNode {
  createDOM(config: EditorConfig): HTMLElement {
    const type = this.getType();
    // A Title heads what follows it; a Subtitle is a line under it.
    const dom = document.createElement(type === "title" ? "h1" : "p");
    addClassNamesToElement(dom, config.theme[type]);
    return dom;
  }

  updateDOM(): false {
    return false;
  }

  insertNewAfter(selection?: RangeSelection, restoreSelection = true): ElementNode {
    // At its end the next line is Normal text; in its middle it splits into
    // two of its style.
    const atEnd = !selection || this.isEmpty() || $isAtEndOfNode(selection.anchor, this);
    const next = atEnd ? $createParagraphNode() : $copyNode(this);
    next.setDirection(this.getDirection());
    this.insertAfter(next, restoreSelection);
    // At its start, the line opened is the Normal text one above it.
    if (selection && !this.isEmpty() && $isAtStartOfNode(selection.anchor, this)) {
      const paragraph = $createParagraphNode();
      paragraph.select();
      this.replace(paragraph, true);
    }
    return next;
  }

  collapseAtStart(): true {
    this.replace($createParagraphNode().setFormat(this.getFormatType()), true);
    return true;
  }

  // Part of one copied keeps its style, as part of a heading does.
  extractWithChild(): true {
    return true;
  }
}

/** The Title text style: the document's name, over everything under it. */
export class TitleNode extends TitleOrSubtitleNode {
  $config() {
    return this.config("title", { extends: TitleOrSubtitleNode, children: "inline" });
  }
}

/** The Subtitle text style: a line under a Title. */
export class SubtitleNode extends TitleOrSubtitleNode {
  $config() {
    return this.config("subtitle", { extends: TitleOrSubtitleNode, children: "inline" });
  }
}

export const $createTitleNode = (): TitleNode => $applyNodeReplacement(new TitleNode());

export const $createSubtitleNode = (): SubtitleNode => $applyNodeReplacement(new SubtitleNode());

export const $isTitleNode = (node: LexicalNode | null | undefined): node is TitleNode =>
  node instanceof TitleNode;

export const $isTitleOrSubtitleNode = (
  node: LexicalNode | null | undefined
): node is TitleOrSubtitleNode => node instanceof TitleOrSubtitleNode;
