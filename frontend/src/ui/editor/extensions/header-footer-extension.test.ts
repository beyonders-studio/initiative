import { $getClipboardDataFromSelection } from "@lexical/clipboard";
import { buildEditorFromExtensions } from "@lexical/extension";
import {
  $addUpdateTag,
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  $getSelection,
  $isElementNode,
  HISTORY_PUSH_TAG,
  type LexicalNode,
  SELECT_ALL_COMMAND,
  UNDO_COMMAND,
} from "lexical";
import { describe, expect, it, onTestFinished } from "vitest";

import { documentExtension } from "@/ui/editor/document-extension";
import {
  $bodyBlocks,
  $createFieldNode,
  $ensureHeaderFooter,
  $getHeaderFooter,
  $getHeaderFooterSetup,
  $selectedHeaderFooter,
  $setHeaderFooterSetup,
  HeaderFooterNode,
  headerFooterOn,
} from "@/ui/editor/extensions/header-footer-extension";
import { $insertPageBreak } from "@/ui/editor/extensions/page-setup-extension";
import { toggleMarkdownSource } from "@/ui/editor/plugins/actions/markdown-toggle-plugin";

const line = (words: string) => $createParagraphNode().append($createTextNode(words));

const setup = () => {
  const editor = buildEditorFromExtensions(
    documentExtension({ collaborative: false, editable: true })
  );
  editor.setRootElement(document.createElement("div"));
  editor.update(
    () => {
      $getRoot().clear().append(line("one"), line("two"));
      $ensureHeaderFooter("header", "default").clear().append(line("top"));
      $ensureHeaderFooter("footer", "default").clear().append(line("bottom"));
    },
    { discrete: true }
  );
  const words = ($nodes: () => LexicalNode[]) =>
    editor.read(() => $nodes().map((node) => node.getTextContent()));
  return { editor, words };
};

describe("headers and footers", () => {
  it("selects all of the text, or all of the one written in", () => {
    const { editor } = setup();
    const selected = (from: "header" | null) => {
      editor.update(
        () => {
          const node = from ? $getHeaderFooter(from, "default") : $bodyBlocks()[1];
          if ($isElementNode(node)) node.selectEnd();
          editor.dispatchCommand(SELECT_ALL_COMMAND, new KeyboardEvent("keydown"));
        },
        { discrete: true }
      );
      return editor.read(() => $getSelection()?.getTextContent());
    };
    expect(selected(null)).toBe("one\ntwo");
    expect(selected("header")).toBe("top");
  });

  it("keeps a line to write on when the text is cleared", () => {
    const { editor, words } = setup();
    editor.update(
      () => {
        for (const block of $bodyBlocks()) block.remove();
      },
      { discrete: true }
    );
    expect(words($bodyBlocks)).toEqual([""]);
  });

  it("joins two of the same made at once", () => {
    const { editor, words } = setup();
    const { root } = editor.getEditorState().toJSON();
    const [header] = root.children.filter((node) => "$" in node === false);
    expect(header.type).toBe(HeaderFooterNode.getType());
    editor.setEditorState(
      editor.parseEditorState({ root: { ...root, children: [header, ...root.children] } } as never)
    );
    editor.update(() => $getHeaderFooter("header", "default")?.append(line("more")), {
      discrete: true,
    });
    editor.update(
      () => {
        for (const node of $getRoot().getChildren()) node.markDirty();
      },
      { discrete: true }
    );
    expect(words(() => $getRoot().getChildren().slice(0, 1))).toEqual(["top\n\ntop\n\nmore"]);
  });

  it("is not broken over pages", () => {
    const { editor, words } = setup();
    editor.update(
      () => {
        $getHeaderFooter("header", "default")?.selectEnd();
        $insertPageBreak();
      },
      { discrete: true }
    );
    expect(words(() => $getRoot().getChildren())).toHaveLength(4);
  });

  it("stays as it is while the text is written as Markdown", () => {
    const { editor, words } = setup();
    editor.update(() => $bodyBlocks()[0].remove(), { discrete: true });
    toggleMarkdownSource(editor, []);
    editor.update(() => {}, { discrete: true });
    expect(words($bodyBlocks)).toEqual(["two"]);
    expect(editor.read(() => $bodyBlocks()[0].getType())).toBe("code");
    expect(editor.read(() => $getHeaderFooter("header", "default")?.getTextContent())).toBe("top");
  });

  it("saves fields and the pages they are for", () => {
    const { editor } = setup();
    editor.update(
      () => {
        const first = $ensureHeaderFooter("footer", "first").clear();
        first.append($createParagraphNode().append($createFieldNode("NUMPAGES")));
        $setHeaderFooterSetup({ firstPage: true, start: 3 });
      },
      { discrete: true }
    );
    const saved = editor.getEditorState().toJSON();
    expect(saved.root).toMatchObject({ $: { titlePg: true, pgNumType: { start: 3 } } });
    editor.setEditorState(editor.parseEditorState(saved));
    editor.read(() => {
      expect($getHeaderFooterSetup()).toEqual({ firstPage: true, evenPages: false, start: 3 });
      expect($getHeaderFooter("footer", "first")?.exportJSON()).toMatchObject({
        type: "headerfooter",
        $: { part: "footer", pages: "first" },
      });
    });
  });

  it("opens the one whose change is undone", () => {
    const { editor } = setup();
    // Lexical says where the caret is only for an editor on the page.
    const root = editor.getRootElement() as HTMLElement;
    document.body.append(root);
    onTestFinished(() => root.remove());
    const write = ($write: () => void) => editor.update($write, { discrete: true });
    const header = root.querySelector<HTMLElement>("[data-header-footer=header]");
    if (header) header.dataset.editing = "";
    write(() => void $getHeaderFooter("header", "default")?.selectEnd());
    write(() => {
      $addUpdateTag(HISTORY_PUSH_TAG);
      $getSelection()?.insertText("ped");
    });
    write(() => void $getRoot().selectEnd());
    editor.dispatchCommand(UNDO_COMMAND, undefined);
    editor.read(() => {
      expect($selectedHeaderFooter()?.getTextContent()).toBe("top");
      expect($getSelection()).toMatchObject({ anchor: { offset: 3 } });
    });
  });

  it("copies a date as the words it shows", () => {
    const { editor } = setup();
    const date = { format: "'the' d", lang: "en" };
    const says = `the ${new Date().getDate()}`;
    editor.update(
      () => {
        const day = $createFieldNode("DATE", date).toggleFormat("bold");
        $getRoot()
          .clear()
          .append(line("On ").append(day, $createTextNode(", \u200bus")));
      },
      { discrete: true }
    );
    editor.update(() => void $getRoot().select(0, 1), { discrete: true });
    const copied = editor.read(() => $getClipboardDataFromSelection($getSelection()));
    expect(copied["text/plain"]).toBe(`On ${says}, \u200bus`);
    expect(copied["text/html"]).toContain(`>${says}<`);
  });
});

describe("headerFooterOn", () => {
  it("counts odd and even from the number the document starts at", () => {
    const pages = (setup: Parameters<typeof headerFooterOn>[1]) =>
      [0, 1, 2].map((page) => headerFooterOn(page, setup));
    expect(pages({ firstPage: false, evenPages: false, start: 1 })).toEqual([
      "default",
      "default",
      "default",
    ]);
    expect(pages({ firstPage: true, evenPages: true, start: 1 })).toEqual([
      "first",
      "even",
      "default",
    ]);
    expect(pages({ firstPage: false, evenPages: true, start: 2 })).toEqual([
      "even",
      "default",
      "even",
    ]);
  });
});
