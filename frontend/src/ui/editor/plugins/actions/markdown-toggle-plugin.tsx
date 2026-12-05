import { $createCodeNode, $isCodeNode } from "@lexical/code";
import {
  $convertFromMarkdownString,
  $convertToMarkdownString,
  type Transformer,
} from "@lexical/markdown";
import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { $createTextNode, $getRoot } from "lexical";

// Both directions use Lexical's CommonMark default (false). This is the
// only configuration that round-trips:
//   Lexical Para A + Para B  →  "A\n\nB"  →  Lexical Para A + Para B
//   Lexical LineBreakNode    →  "\\\n"     →  Lexical LineBreakNode
// With shouldPreserveNewLines=true on export, paragraphs collapse to a
// single `\n` — indistinguishable from a soft break — and the round trip
// loses paragraph structure. The cost of `false` is that LineBreakNode
// serializes as the CommonMark hard-break (`\\\n`, a literal backslash
// before the newline) rather than a bare `\n`. A bare `\n` for soft
// breaks isn't viable here: on re-import CommonMark treats it as
// whitespace and the break is lost entirely.
const PRESERVE_NEWLINES_ON_IMPORT = false;
const PRESERVE_NEWLINES_ON_EXPORT = false;

/** Whether the body is its own Markdown source, as the toggle below leaves it. */
export const $isMarkdownSource = (): boolean => {
  const firstChild = $getRoot().getFirstChild();
  return $isCodeNode(firstChild) && firstChild.getLanguage() === "markdown";
};

/** Swaps the body for its Markdown source in a code block, or back. */
export function useMarkdownToggle(transformers: Array<Transformer>) {
  const [editor] = useLexicalComposerContext();

  return () => {
    editor.update(() => {
      const root = $getRoot();
      const firstChild = root.getFirstChild();
      if ($isMarkdownSource()) {
        $convertFromMarkdownString(
          firstChild?.getTextContent() ?? "",
          transformers,
          undefined, // node
          PRESERVE_NEWLINES_ON_IMPORT
        );
      } else {
        const markdown = $convertToMarkdownString(
          transformers,
          undefined, //node
          PRESERVE_NEWLINES_ON_EXPORT
        );
        const codeNode = $createCodeNode("markdown");
        codeNode.append($createTextNode(markdown));
        root.clear().append(codeNode);
        if (markdown.length === 0) {
          codeNode.select();
        }
      }
    });
  };
}
