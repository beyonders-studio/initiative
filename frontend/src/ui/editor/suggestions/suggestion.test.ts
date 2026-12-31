import { buildEditorFromExtensions } from "@lexical/extension";
import { ListExtension } from "@lexical/list";
import { $createHeadingNode, RichTextExtension } from "@lexical/rich-text";
import { $patchStyleText, $setBlocksType } from "@lexical/selection";
import {
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  $getSelection,
  $isElementNode,
  $isLineBreakNode,
  $isTextNode,
  defineExtension,
  type ElementNode,
  type LexicalEditor,
  type LexicalNode,
  type TextNode,
} from "lexical";
import { describe, expect, it } from "vitest";

import {
  $listSuggestions,
  $settle,
  $suggestBreak,
  $suggestDeletion,
  $suggestFormat,
  $suggestFormatting,
  $suggestionOf,
  $suggestRemovingSelection,
  $suggestText,
} from "./suggestion";

const ME = 7;
const THEM = 9;

function makeEditor(...paragraphs: string[]): LexicalEditor {
  const editor = buildEditorFromExtensions(
    defineExtension({
      name: "@test/suggestions",
      dependencies: [RichTextExtension, ListExtension],
      onError: (error) => {
        throw error;
      },
    })
  );
  update(editor, () => {
    $getRoot()
      .clear()
      .append(
        ...paragraphs.map((text) =>
          $createParagraphNode().append(...(text ? [$createTextNode(text)] : []))
        )
      );
  });
  return editor;
}

function update(editor: LexicalEditor, fn: () => void) {
  editor.update(fn, { discrete: true });
}

/** The `index`th paragraph's first text node. */
const $text = (index: number) =>
  ($getRoot().getChildAtIndex(index) as ElementNode).getFirstDescendant() as TextNode;

/** Each paragraph with its marks: [+added], [-deleted], [~formatted], and ¶+
 *  or ¶- before a block whose break is suggested. */
function show(editor: LexicalEditor): string[] {
  return editor.getEditorState().read(() =>
    $getRoot()
      .getChildren()
      .map((block) => {
        const mark = (node: LexicalNode, text: string) => {
          const suggestion = $suggestionOf(node);
          const signs: Record<string, string> = { insert: "+", delete: "-", format: "~" };
          const sign = signs[suggestion?.kind ?? ""];
          return sign ? `[${sign}${text}]` : text;
        };
        const words = ($isElementNode(block) ? block.getChildren() : [])
          .map((node) =>
            $isLineBreakNode(node)
              ? mark(node, "↵")
              : $isTextNode(node)
                ? mark(node, node.getTextContent())
                : ""
          )
          .join("");
        const brk = $suggestionOf(block)?.kind;
        return `${brk === "split" ? "¶+" : brk === "join" ? "¶-" : ""}${words}`;
      })
  );
}

describe("suggesting", () => {
  it("adds typed words as one suggestion that typing on extends", () => {
    const editor = makeEditor("The cat sat");
    update(editor, () => {
      $text(0).select(3, 3);
      $suggestText(" big", ME);
      $suggestText(" fat", ME);
    });
    expect(show(editor)).toEqual(["The[+ big fat] cat sat"]);
    expect(editor.getEditorState().read($listSuggestions)).toMatchObject([
      { by: ME, inserted: " big fat", deleted: "" },
    ]);
  });

  it("marks deleted words and grows the deletion as Backspace goes on", () => {
    const editor = makeEditor("The cat sat");
    update(editor, () => {
      $text(0).select(7, 7);
      $suggestDeletion(ME, true, "character");
      $suggestDeletion(ME, true, "character");
    });
    expect(show(editor)).toEqual(["The c[-at] sat"]);
    expect(editor.getEditorState().read($listSuggestions)).toHaveLength(1);
  });

  it("makes typing over a selection one replacement", () => {
    const editor = makeEditor("The cat sat");
    update(editor, () => {
      $text(0).select(4, 7);
      $suggestText("dog", ME);
    });
    expect(show(editor)).toEqual(["The [-cat][+dog] sat"]);
    expect(editor.getEditorState().read($listSuggestions)).toMatchObject([
      { inserted: "dog", deleted: "cat" },
    ]);
  });

  it("takes your own suggested words away outright and moves past anybody else's", () => {
    const editor = makeEditor("The cat");
    update(editor, () => {
      $text(0).select(7, 7);
      $suggestText("s", ME);
      $suggestDeletion(ME, true, "character");
    });
    expect(show(editor)).toEqual(["The cat"]);

    update(editor, () => {
      $text(0).select(4, 4);
      $suggestText("x", THEM);
    });
    update(editor, () => {
      // After their "x": the first Backspace steps over it, the second takes
      // the space before it.
      ($text(0).getNextSibling() as TextNode).select(1, 1);
      $suggestDeletion(ME, true, "character");
      $suggestDeletion(ME, true, "character");
    });
    expect(show(editor)).toEqual(["The[- ][+x]cat"]);
  });

  it("suggests new paragraphs, blank ones included, and a paragraph joined", () => {
    const editor = makeEditor("One two", "Three");
    update(editor, () => {
      $text(0).select(3, 3);
      $suggestBreak(ME);
    });
    expect(show(editor)).toEqual(["One", "¶+ two", "Three"]);

    update(editor, () => {
      $text(2).select(0, 0);
      $suggestDeletion(ME, true, "character");
    });
    expect(show(editor)).toEqual(["One", "¶+ two", "¶-Three"]);

    const pasted = makeEditor("One");
    update(pasted, () => {
      $text(0).select(3, 3);
      $suggestText(" two\r\n\nThree", ME);
    });
    expect(show(pasted)).toEqual(["One[+ two]", "¶+", "¶+[+Three]"]);
  });

  it("suggests a format, keeping the format the words had", () => {
    const editor = makeEditor("The cat sat");
    update(editor, () => {
      $text(0).select(4, 7);
      $suggestFormat(ME, "italic");
    });
    expect(show(editor)).toEqual(["The [~cat] sat"]);
    expect(editor.getEditorState().read($listSuggestions)).toMatchObject([
      { formatsOn: ["italic"], formatsOff: [] },
    ]);

    // Turned back, it is no change at all.
    update(editor, () => {
      ($text(0).getNextSibling() as TextNode).select(0, 3);
      $suggestFormat(ME, "italic");
    });
    expect(show(editor)).toEqual(["The cat sat"]);
  });

  it("suggests a font, a size and a color, keeping what the words had", () => {
    const editor = makeEditor("The cat sat");
    const patch = (styles: Record<string, string | null>) =>
      update(editor, () => {
        const selection = $getSelection();
        if (selection) $suggestFormatting(ME, () => $patchStyleText(selection, styles));
      });
    const cat = () => editor.getEditorState().read(() => $text(0).getNextSibling() as TextNode);
    update(editor, () => {
      $text(0).setStyle("color: red;").select(4, 7);
    });
    patch({ color: "blue", "font-size": "20px" });
    expect(show(editor)).toEqual(["The [~cat] sat"]);
    expect(editor.getEditorState().read($listSuggestions)).toMatchObject([
      { formatsOn: [], styles: { color: "blue", "font-size": "20px" } },
    ]);
    // Rejecting reads it back as it was; so does changing it back by hand.
    patch({ color: "red" });
    expect(editor.getEditorState().read($listSuggestions)[0].styles).toEqual({
      "font-size": "20px",
    });
    update(editor, () => $settle(false));
    expect(show(editor)).toEqual(["The cat sat"]);
    expect(editor.getEditorState().read(() => $text(0).getStyle())).toBe("color: red;");

    update(editor, () => $text(0).select(4, 7));
    patch({ color: "blue" });
    patch({ color: null });
    expect(editor.getEditorState().read($listSuggestions)[0].styles).toEqual({ color: "" });
    update(editor, () => $settle(true));
    expect(editor.getEditorState().read(() => cat().getStyle())).toBe("");
  });

  it("puts back only what it changed, blank paragraphs kept as they were", () => {
    const editor = makeEditor("The cat", "", "sat");
    update(editor, () => {
      $getRoot().select(0, 3);
      const selection = $getSelection();
      if (selection)
        $suggestFormatting(ME, () => $patchStyleText(selection, { "font-size": "20px" }));
    });
    // A color set outright, on words whose size is suggested.
    update(editor, () => $patchStyleText($getRoot().select(0, 3), { color: "red" }));
    update(editor, () => $settle(false));
    editor.getEditorState().read(() => {
      expect($text(0).getStyle()).toBe("color: red;");
      expect(($getRoot().getChildAtIndex(1) as ElementNode).getTextStyle()).toBe("color: red;");
    });
  });

  it("suggests how paragraphs look at a caret, keeping what they had", () => {
    const editor = makeEditor("The cat", "Sat");
    const suggest = (by: number, edit: (block: ElementNode) => void) =>
      update(editor, () => {
        $text(0).select(2, 2);
        $suggestFormatting(by, () => edit($getRoot().getFirstChild() as ElementNode));
      });
    const looks = () => editor.getEditorState().read($listSuggestions);
    const format = () =>
      editor
        .getEditorState()
        .read(() => ($getRoot().getFirstChild() as ElementNode).getFormatType());

    suggest(ME, (block) => block.setFormat("center"));
    suggest(ME, () => $setBlocksType($getSelection(), () => $createHeadingNode("h2")));
    expect(looks()).toMatchObject([
      {
        by: ME,
        looks: [
          { key: "type", was: "paragraph", now: "h2" },
          { key: "align", was: null, now: "center" },
        ],
      },
    ]);
    // It is one person's, and nobody else's edit changes it.
    suggest(THEM, (block) => block.setFormat("right"));
    expect(format()).toBe("center");
    // Changed back by hand, that part is no longer suggested.
    suggest(ME, (block) => block.setFormat("left"));
    expect(looks()[0].looks).toEqual([{ key: "type", was: "paragraph", now: "h2" }]);
    // An alignment set outright since outlives rejecting the heading.
    update(editor, () => {
      ($getRoot().getFirstChild() as ElementNode).setFormat("justify");
    });
    update(editor, () => $settle(false));
    expect(looks()).toEqual([]);
    expect(format()).toBe("justify");
    expect(editor.getEditorState().read(() => $getRoot().getFirstChild()?.getType())).toBe(
      "paragraph"
    );
  });

  it("leaves the look of words somebody else is changing alone", () => {
    const editor = makeEditor("The cat sat");
    update(editor, () => {
      $text(0).select(4, 7);
      $suggestRemovingSelection(THEM);
    });
    update(editor, () => {
      const selection = $getRoot().select(0, 1);
      $suggestFormatting(ME, () => $patchStyleText(selection, { color: "blue" }));
    });
    expect(show(editor)).toEqual(["[~The ][-cat][~ sat]"]);
    const styles = editor
      .getEditorState()
      .read(() =>
        ($getRoot().getFirstChild() as ElementNode)
          .getChildren()
          .map((node) => (node as TextNode).getStyle())
      );
    expect(styles[1]).toBe("");
  });

  it("leaves somebody else's change of format theirs", () => {
    const editor = makeEditor("The cat sat");
    update(editor, () => {
      $text(0).select(4, 7);
      $suggestFormat(THEM, "italic");
    });
    update(editor, () => {
      ($text(0).getNextSibling() as TextNode).select(0, 3);
      $suggestFormat(ME, "bold");
    });
    expect(editor.getEditorState().read($listSuggestions)).toMatchObject([
      { by: THEM, formatsOn: ["italic"] },
    ]);

    // Nor does deleting the words take it over: rejecting the deletion would
    // take their change with it.
    update(editor, () => {
      ($text(0).getNextSibling() as TextNode).select(0, 3);
      $suggestRemovingSelection(ME);
    });
    expect(editor.getEditorState().read($listSuggestions)).toMatchObject([
      { by: THEM, formatsOn: ["italic"] },
    ]);
  });
});

describe("settling", () => {
  function suggested() {
    const editor = makeEditor("The cat sat", "On the mat");
    update(editor, () => {
      $text(0).select(4, 7);
      $suggestText("dog", ME);
    });
    update(editor, () => {
      $text(1).select(0, 0);
      $suggestDeletion(THEM, true, "character");
    });
    update(editor, () => {
      $text(0).select(0, 3);
      $suggestFormat(ME, "bold");
    });
    return editor;
  }

  it("accepts every suggestion", () => {
    const editor = suggested();
    update(editor, () => $settle(true));
    expect(show(editor)).toEqual(["The dog satOn the mat"]);
    expect(editor.getEditorState().read(() => $text(0).hasFormat("bold"))).toBe(true);
  });

  it("rejects every suggestion", () => {
    const editor = suggested();
    update(editor, () => $settle(false));
    expect(show(editor)).toEqual(["The cat sat", "On the mat"]);
    expect(editor.getEditorState().read(() => $text(0).hasFormat("bold"))).toBe(false);
  });

  it("settles one suggestion and leaves the rest", () => {
    const editor = suggested();
    const replacement = editor
      .getEditorState()
      .read($listSuggestions)
      .find((suggestion) => suggestion.inserted === "dog");
    update(editor, () => $settle(false, replacement?.id));
    expect(show(editor)).toEqual(["[~The] cat sat", "¶-On the mat"]);
  });

  it("merges a rejected paragraph break back", () => {
    const editor = makeEditor("One two");
    update(editor, () => {
      $text(0).select(3, 3);
      $suggestBreak(ME);
    });
    update(editor, () => $settle(false));
    expect(show(editor)).toEqual(["One two"]);
  });
});
