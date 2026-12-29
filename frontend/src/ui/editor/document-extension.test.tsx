import { $isListNode } from "@lexical/list";
import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { LexicalExtensionComposer } from "@lexical/react/LexicalExtensionComposer";
import { act, render } from "@testing-library/react";
import {
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  $isElementNode,
  KEY_DOWN_COMMAND,
  type LexicalEditor,
} from "lexical";
import { describe, expect, it } from "vitest";

import { InitiativeExtension } from "@/components/editor/initiative-extension";

import { documentExtension } from "./document-extension";
import {
  $setBullet,
  $setNumberFormat,
  type Bullet,
  parseBullet,
} from "./extensions/list-extension";

function Grab({ take }: { take: (editor: LexicalEditor) => void }): null {
  const [editor] = useLexicalComposerContext();
  take(editor);
  return null;
}

/** A real document's editor, holding one line of text. */
function documentWith(line: string): LexicalEditor {
  let editor!: LexicalEditor;
  render(
    <LexicalExtensionComposer
      extension={documentExtension({
        collaborative: false,
        editable: true,
        extension: InitiativeExtension,
      })}
      contentEditable={null}
    >
      <Grab
        take={(found) => {
          editor = found;
        }}
      />
    </LexicalExtensionComposer>
  );

  act(() =>
    editor.update(
      () => {
        const paragraph = $createParagraphNode();
        paragraph.append($createTextNode(line));
        $getRoot().clear().append(paragraph);
        paragraph.selectEnd();
      },
      { discrete: true }
    )
  );
  return editor;
}

/** The types of the nodes a line of text turns into, in a real document. */
function typedIntoADocument(line: string): string[] {
  const editor = documentWith(line);
  const types: string[] = [];
  editor.getEditorState().read(() => {
    const paragraph = $getRoot().getFirstChildOrThrow();
    for (const node of $isElementNode(paragraph) ? paragraph.getChildren() : []) {
      types.push(node.getType());
    }
  });
  return types;
}

describe("what the document editor makes of what is typed", () => {
  it("leaves a word after # as plain text", () => {
    // The picker reads what is being typed out of ordinary text, so anything
    // that claims `#` for itself takes the trigger away from references.
    expect(typedIntoADocument("see #launch")).toEqual(["text"]);
  });

  it("still leaves prose alone", () => {
    expect(typedIntoADocument("see the launch")).toEqual(["text"]);
  });
});

describe("a document's lists", () => {
  it("are made and ended from the keyboard, a numbered level counting as chosen", () => {
    const editor = documentWith("first");
    const root = document.createElement("div");
    act(() => editor.setRootElement(root));
    // Ctrl+Shift+7, or ⇧⌘7 on a Mac.
    const press = (code: string) =>
      act(() =>
        editor.update(
          () =>
            editor.dispatchCommand(
              KEY_DOWN_COMMAND,
              new KeyboardEvent("keydown", { code, ctrlKey: true, metaKey: true, shiftKey: true })
            ),
          { discrete: true }
        )
      );
    const $list = () => {
      const list = $getRoot().getFirstChild();
      return $isListNode(list) ? list : null;
    };

    press("Digit7");
    expect(editor.read(() => $list()?.getListType())).toBe("number");

    act(() => editor.update(() => $setNumberFormat($list()!, "lower-alpha"), { discrete: true }));
    expect(root.querySelector("ol")?.style.listStyleType).toBe("lower-alpha");
    expect(JSON.stringify(editor.getEditorState())).toContain('"numberFormat":"lower-alpha"');

    // Another list's keys turn it into that list, which counts no way.
    press("Digit8");
    expect(editor.read(() => $list()?.getListType())).toBe("bullet");
    expect(root.querySelector("ul")?.style.listStyleType).toBe("");

    // A bullet of its own is a character or a picture, and nothing else.
    const mark = (bullet: unknown) =>
      act(() => editor.update(() => $setBullet($list()!, bullet as Bullet), { discrete: true }));
    const bulleted = () => {
      const list = root.querySelector("ul")!;
      return [list.style.listStyleType, list.style.getPropertyValue("--picture-bullet")];
    };
    mark("→");
    expect(bulleted()).toEqual(['"→\u00a0\u00a0"', ""]);
    expect(JSON.stringify(editor.getEditorState())).toContain('"bullet":"→"');
    mark({ src: '/uploads/1/a")b.png' });
    expect(bulleted()).toEqual(["", 'url("/uploads/1/a%22)b.png?size=display")']);
    mark(undefined);
    expect(bulleted()).toEqual(["", ""]);
    for (const refused of ["two words", " ", { src: "javascript:alert(1)" }, { src: "" }, 7]) {
      expect(parseBullet(refused)).toBeUndefined();
    }

    // Its own keys end it.
    press("Digit8");
    expect(editor.read($list)).toBeNull();
  });
});
