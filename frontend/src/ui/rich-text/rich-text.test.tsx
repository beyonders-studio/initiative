import type { TextMatchTransformer } from "@lexical/markdown";
import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  $create,
  $getRoot,
  $getSelection,
  $isRangeSelection,
  $isTextNode,
  DecoratorNode,
  defineExtension,
  INSERT_PARAGRAPH_COMMAND,
  KEY_DOWN_COMMAND,
  type LexicalEditor,
  PASTE_COMMAND,
} from "lexical";
import { createRef, useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { chooseFile } from "@/__tests__/helpers/chooseFile";
import { Field } from "@/ui/field";
import { $selectSource } from "@/ui/markdown/source";

import { MORE_FORMATS, RICH_TEXT_FORMATS } from "./markdown";
import { RichText, type RichTextHandle, type RichTextProps } from "./rich-text";
import { $markdownNode } from "./source";
import { linkAddress } from "./toolbar";

// jsdom lays nothing out, which Lexical asks of a range.
Range.prototype.getBoundingClientRect ??= () => new DOMRect();

let editor: LexicalEditor;
const Handle = () => {
  [editor] = useLexicalComposerContext();
  return null;
};

/** The editor as a form holds it, with what it said so far. */
const open = async (value: string, props: Partial<RichTextProps> = {}) => {
  const said = vi.fn<(markdown: string) => void>();
  let set: (value: string) => void = () => {};
  const Form = () => {
    const [held, setHeld] = useState(value);
    set = setHeld;
    return (
      <Field label="Notes" hint="Shown to everyone.">
        <RichText
          value={held}
          onChange={(markdown) => {
            said(markdown);
            setHeld(markdown);
          }}
          {...props}
        >
          <Handle />
          {props.children}
        </RichText>
      </Field>
    );
  };
  render(
    <>
      <Form />
      <button type="button">Elsewhere</button>
    </>
  );
  const text = await screen.findByLabelText("Notes", { selector: "[data-lexical-editor]" });
  return { said, text, set: (next: string) => act(() => set(next)) };
};
const update = (change: () => void) => act(async () => editor.update(change, { discrete: true }));
const paste = (data: Record<string, string>, files: File[] = []) =>
  act(async () => {
    const event = new Event("paste", { cancelable: true });
    Object.assign(event, {
      clipboardData: {
        getData: (type: string) => data[type] ?? "",
        types: [...Object.keys(data), ...(files.length ? ["Files"] : [])],
        files,
      },
    });
    editor.update(() => void $getRoot().selectEnd());
    editor.dispatchCommand(PASTE_COMMAND, event as ClipboardEvent);
  });
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const textStyle = () => screen.getByRole("combobox", { name: /^Text style/ });
const pickStyle = async (name: string) => {
  await userEvent.click(textStyle());
  await userEvent.click(await screen.findByRole("option", { name }));
};

describe("RichText", () => {
  it("is a field's control, and shows the text without its marks", async () => {
    const { said, text } = await open("## Steps\n\n**Water**: hot\n\n- one");

    expect(text).toHaveAccessibleName("Notes");
    expect(text).toHaveAccessibleDescription("Shown to everyone.");
    expect(screen.getByRole("textbox", { name: "Notes" })).toBe(text);
    expect(screen.getByRole("heading", { name: "Steps", level: 2 })).toBeInTheDocument();
    expect(screen.getByText("Water").closest("strong")).not.toBeNull();
    expect(screen.getByRole("listitem")).toHaveTextContent("one");

    await userEvent.click(screen.getByText("Notes"));
    await userEvent.click(button("Elsewhere"));
    expect(said).not.toHaveBeenCalled();
  });

  it("formats the selection from its buttons", async () => {
    const { said } = await open("one");
    await update(() => void $getRoot().select(0));
    await update(() => void $getRoot().getFirstDescendant()?.selectStart());
    await update(() => {
      const selection = $getSelection();
      if ($isRangeSelection(selection)) selection.focus.offset = 3;
    });

    expect(button("Bold")).toHaveAttribute("aria-pressed", "false");
    await userEvent.click(button("Bold"));
    expect(said).toHaveBeenLastCalledWith("**one**");
    expect(button("Bold")).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(button("Bulleted list"));
    expect(said).toHaveBeenLastCalledWith("- **one**");
    await userEvent.click(button("Bulleted list"));
    await pickStyle("Heading 2");
    expect(said).toHaveBeenLastCalledWith("## **one**");
  });

  it("adds, changes and removes a link", async () => {
    const { said } = await open("see");
    await update(() => void $getRoot().getFirstDescendant()?.selectStart());
    await update(() => {
      const selection = $getSelection();
      if ($isRangeSelection(selection)) selection.focus.offset = 3;
    });

    await userEvent.click(button("Insert link"));
    const address = screen.getByLabelText("Link address");
    await userEvent.type(address, "javascript:a{Enter}");
    expect(screen.getByRole("alert")).toHaveTextContent(/web address/);
    expect(said).not.toHaveBeenCalled();
    await userEvent.clear(address);
    await userEvent.type(address, "a.test/b{Enter}");
    expect(said).toHaveBeenLastCalledWith("[see](https://a.test/b)");

    await userEvent.click(button("Insert link"));
    expect(screen.getByLabelText("Link address")).toHaveValue("https://a.test/b");
    await userEvent.type(screen.getByLabelText("Link address"), "c");
    await userEvent.click(button("Save link"));
    expect(said).toHaveBeenLastCalledWith("[see](https://a.test/bc)");

    await userEvent.click(button("Remove link"));
    expect(said).toHaveBeenLastCalledWith("see");
  });

  it("says focus left only when it leaves the text and its controls", async () => {
    const left = vi.fn();
    await open("one", { onBlur: left });
    await userEvent.click(button("Bold"));
    await userEvent.click(textStyle());
    await userEvent.keyboard("{Escape}");
    button("Bold").focus();
    textStyle().focus();
    expect(left).not.toHaveBeenCalled();
    act(() => button("Elsewhere").focus());
    expect(left).toHaveBeenCalledTimes(1);
  });

  it("shows another value it is given, and says nothing of it", async () => {
    const { said, text, set } = await open("one");
    await update(() => void $getRoot().selectEnd().insertText(" more"));
    expect(said).toHaveBeenLastCalledWith("one more");
    set("**two**");
    expect(text).toHaveTextContent(/^two$/);
    expect(said).toHaveBeenCalledTimes(1);
  });

  it("keeps the words of what is pasted, in the formats it has", async () => {
    const { said } = await open("");
    await paste({
      "text/html": `<h2><b>Title</b></h2><p>a <u>b</u> <code>c</code> <b>d</b>
        <a href="javascript:x">e</a><img src="/f.png" alt="f"></p>
        <blockquote>quote</blockquote>
        <table><tr><td>1</td><td>2</td></tr><tr><td>3</td></tr></table>
        <ul><li>one<ul><li>two</li></ul></li><li><p>three</p><p>four</p></li></ul>`,
      "text/plain": "not this",
    });
    expect(said).toHaveBeenLastCalledWith(
      "## Title\n\na b c **d** e\n\nquote\n\n1 2\n\n3\n\n- one\n- two\n- three\n  four"
    );
  });

  it("keeps pasted empty lines, and a list item's words after a list in it", async () => {
    const { said } = await open("");
    await paste({
      "text/html": `<p><br>First <br> <br>Second<br></p>
        <ul><li>Parent<ul><li>Child</li></ul>more</li>
        <li>Next<blockquote><p>one</p><p>two</p></blockquote></li></ul>`,
    });
    expect(said).toHaveBeenLastCalledWith(
      "\\\nFirst\n\\\nSecond\n\n- Parent\n  more\n- Child\n- Next\n  one\n  two"
    );
  });

  it("adds a link at the end of text nobody has been in", async () => {
    const { said } = await open("see [b](/b)");
    await userEvent.click(button("Insert link"));
    await userEvent.type(screen.getByLabelText("Link address"), "a.test{Enter}");
    expect(said).toHaveBeenLastCalledWith("see [b](/b)[a.test](https://a.test)");
  });

  it("holds one line of bold, italic and links where that is all it is for", async () => {
    const { said, text } = await open("one", {
      formats: ["bold", "italic", "link"],
      singleLine: true,
    });
    expect(text).toHaveAttribute("aria-multiline", "false");
    expect(screen.queryByRole("button", { name: /list/ })).toBeNull();
    expect(screen.queryByRole("combobox")).toBeNull();

    await update(() => void $getRoot().selectEnd());
    await act(async () => editor.dispatchCommand(INSERT_PARAGRAPH_COMMAND, undefined));
    expect(said).not.toHaveBeenCalled();
    await paste({ "text/plain": " two\n\nthree" });
    expect(said).toHaveBeenLastCalledWith("one two three");
    await paste({ "text/html": "<h1> # a</h1><ul><li><i>b</i></li></ul>" });
    expect(said).toHaveBeenLastCalledWith("one two three# a _b_");
  });

  it("is read without its controls", async () => {
    render(<RichText readOnly value="**a** [b](/c)" aria-label="Notes" />);
    expect((await screen.findByText("a")).closest("strong")).not.toBeNull();
    expect(screen.getByRole("link", { name: "b" })).toBeInTheDocument();
    expect(screen.queryByRole("toolbar")).toBeNull();
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("holds the app's own nodes, written as the app writes them", async () => {
    class TokenNode extends DecoratorNode<string> {
      __name = "";
      $config() {
        return this.config("token", { extends: DecoratorNode });
      }
      static clone(node: TokenNode) {
        const copy = new TokenNode(node.__key);
        copy.__name = node.__name;
        return copy;
      }
      createDOM() {
        return document.createElement("span");
      }
      updateDOM() {
        return false;
      }
      isInline() {
        return true;
      }
      decorate() {
        return `<${this.__name}>`;
      }
    }
    const token: TextMatchTransformer = {
      type: "text-match",
      dependencies: [TokenNode],
      regExp: /\{\{(\w+)\}\}$/,
      importRegExp: /\{\{(\w+)\}\}/,
      replace: (node, match) => {
        const made = $create(TokenNode);
        made.__name = match[1];
        node.replace(made);
      },
      export: (node) => (node instanceof TokenNode ? `{{${node.__name}}}` : null),
    };
    const { said, text } = await open("Hi {{first_name}}, _hi_ {{last_name}}", {
      extension: defineExtension({ name: "test/token", nodes: [TokenNode] }),
      transformers: [token],
    });
    await waitFor(() => expect(text).toHaveTextContent("Hi <first_name>, hi <last_name>"));
    expect(said).not.toHaveBeenCalled();
    await update(() => void $getRoot().selectEnd().insertText("! a_b"));
    expect(said).toHaveBeenLastCalledWith("Hi {{first_name}}, _hi_ {{last_name}}! a\\_b");
  });
});

describe("the formats an app asks for", () => {
  const formats = [...RICH_TEXT_FORMATS, ...MORE_FORMATS];
  // In one go: jsdom's own selection, heard of in between, isn't the editor's.
  const type = (text: string) =>
    act(async () => {
      for (const char of text) {
        editor.update(
          () => {
            const selection = $getSelection();
            if (!$isRangeSelection(selection)) return;
            if (char === "\n") editor.dispatchCommand(INSERT_PARAGRAPH_COMMAND, undefined);
            else selection.insertText(char);
          },
          { discrete: true }
        );
      }
    });
  const press = (code: string, init: KeyboardEventInit = {}) =>
    act(async () => {
      const event = new KeyboardEvent("keydown", {
        code,
        ctrlKey: true,
        cancelable: true,
        ...init,
      });
      editor.dispatchCommand(KEY_DOWN_COMMAND, event);
    });
  const end = () => update(() => void $getRoot().selectEnd());

  it("are written by typing their marks", async () => {
    const { said } = await open("", { formats });
    await end();
    await type("~~a~~ `b` \n> c\nd\n\n- [ ] e\nf");
    expect(said).toHaveBeenLastCalledWith("~~a~~ `b`\n\n> c\n>\n> d\n\n- [ ] e\n- [ ] f");
    await press("BracketRight");
    expect(said).toHaveBeenLastCalledWith("~~a~~ `b`\n\n> c\n>\n> d\n\n- [ ] e\n  - [ ] f");
    await press("BracketLeft");
    expect(said).toHaveBeenLastCalledWith("~~a~~ `b`\n\n> c\n>\n> d\n\n- [ ] e\n- [ ] f");
  });

  it("have buttons and keys", async () => {
    const { said } = await open("a", { formats });
    await update(() => void $getRoot().getFirstDescendant()?.selectStart());
    for (const [style, markdown] of [
      ["Quote", "> a"],
      ["Heading 2", "> ## a"],
      ["Quote", "> a"],
      ["Normal text", "a"],
      ["Code block", "```\na\n```"],
      ["Heading 1", "# a"],
      ["Quote", "> a"],
      ["Code block", "> ```\n> a\n> ```"],
      ["Quote", "> a"],
      ["Normal text", "a"],
    ]) {
      await pickStyle(style);
      expect(said).toHaveBeenLastCalledWith(markdown);
      expect(textStyle()).toHaveAccessibleName(`Text style: ${style}`);
    }
    await press("Digit9", { shiftKey: true });
    expect(said).toHaveBeenLastCalledWith("- [ ] a");
    expect(button("Checklist")).toHaveAttribute("aria-pressed", "true");
  });

  it.each(["a", "- [ ] a"])("have keys for the marks: %j", async (markdown) => {
    const { said } = await open(markdown, { formats });
    await act(async () => {
      editor.update(
        () => {
          const text = $getRoot().getFirstDescendant();
          if ($isTextNode(text)) text.select(0, 1);
        },
        { discrete: true }
      );
      for (const init of [{ code: "KeyE" }, { code: "KeyX", shiftKey: true }]) {
        const event = new KeyboardEvent("keydown", { ctrlKey: true, cancelable: true, ...init });
        editor.dispatchCommand(KEY_DOWN_COMMAND, event);
        editor.update(() => {}, { discrete: true });
      }
    });
    expect(said).toHaveBeenLastCalledWith(markdown.replace("a", "~~`a`~~"));
  });

  it("have boxes that tick from the keyboard", async () => {
    const { said } = await open("- [ ] a\n- [x] b", { formats });
    const [a, b] = screen.getAllByRole("checkbox");
    expect(a).toHaveAttribute("aria-checked", "false");
    expect(b).toHaveAttribute("aria-checked", "true");
    act(() => a.focus());
    await userEvent.keyboard(" ");
    expect(said).toHaveBeenLastCalledWith("- [x] a\n- [x] b");
  });

  it.each([
    ["- [ ] a\n- b", "- [x] a\n- b"],
    ["1. [ ] a\n2. b", "1. [x] a\n2. b"],
  ])("have a box on one item of a list: %j", async (markdown, ticked) => {
    const { said } = await open(markdown, { formats });
    const box = screen.getByRole("checkbox");
    expect(box).toHaveAttribute("aria-checked", "false");
    expect(box).toHaveClass("before:border");
    act(() => box.focus());
    await userEvent.keyboard(" ");
    expect(box).toHaveAttribute("aria-checked", "true");
    expect(said).toHaveBeenLastCalledWith(ticked);
  });

  it("are kept of what is pasted", async () => {
    const { said } = await open("", { formats });
    await paste({
      "text/html": `<p><s>a</s> <code>b</code></p><blockquote><p>c</p><ul><li>d</li></ul></blockquote>
        <pre><code>e\n  f\n</code></pre>
        <ul><li><input type="checkbox" checked> g<ul><li>h</li></ul></li></ul>
        <ol><li>i</li><li><input type="checkbox"> j</li></ol>`,
    });
    expect(said).toHaveBeenLastCalledWith(
      "~~a~~ `b`\n\n> c\n>\n> - d\n\n```\ne\n  f\n```\n\n- [x] g\n  - h\n\n1. i\n2. [ ] j"
    );
  });

  it("read pasted text as Markdown where asked, and not in code", async () => {
    const { said } = await open("", { formats, pasteMarkdown: true });
    await paste({ "text/plain": "**a**\n\n- b" });
    expect(said).toHaveBeenLastCalledWith("**a**\n\n- b");
  });
  it("keep what is pasted in code as it is", async () => {
    const { said } = await open("```\na\n```", { formats, pasteMarkdown: true });
    await paste({ "text/plain": "**b**\n- c", "text/html": "<b>no</b>" });
    expect(said).toHaveBeenLastCalledWith("```\na**b**\n- c\n```");
  });

  it("have a bare address as a link, written as it was", async () => {
    const { said } = await open("see (https://a.test/b_c)", { formats });
    expect(screen.getByRole("link")).toHaveAttribute("href", "https://a.test/b_c");
    expect(said).not.toHaveBeenCalled();
    await end();
    await type(" so");
    expect(said).toHaveBeenLastCalledWith("see (https://a.test/b_c) so");
  });
});

describe("what the app has in it", () => {
  const file = new File(["x"], "my cat.png", { type: "image/png" });

  it("shows pictures from where the app says, and the rest by name", async () => {
    const { said } = await open('![a](/uploads/1.png "t") ![b](https://else.test/b.png)', {
      pictures: { show: (src) => (src.startsWith("/uploads/") ? `${src}?x` : null) },
    });
    expect(await screen.findByRole("img", { name: "a" })).toHaveAttribute(
      "src",
      "/uploads/1.png?x"
    );
    expect(screen.getAllByRole("img")).toHaveLength(1);
    expect(screen.getByText("b")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Image" })).toBeNull();
    await update(() => void $getRoot().selectEnd().insertText("!"));
    expect(said).toHaveBeenLastCalledWith(
      '![a](/uploads/1.png "t") ![b](https://else.test/b.png)!'
    );
  });

  it("keeps a pasted picture, and lets its words be changed", async () => {
    let keep: (address: string) => void = () => {};
    const upload = vi.fn(() => new Promise<string>((done) => (keep = done)));
    const { said } = await open("a", { pictures: { show: (src) => src, upload } });
    await paste({ "text/html": '<img src="https://else.test/b.png">' }, [file]);
    expect(upload).toHaveBeenCalledWith(file);
    expect(await screen.findByText("Uploading my cat…")).toBeInTheDocument();
    await act(async () => keep("/uploads/2.png"));
    expect(said).toHaveBeenLastCalledWith("a\n![my cat](/uploads/2.png)");

    await userEvent.click(screen.getByRole("img", { name: "my cat" }));
    const words = screen.getByLabelText("Alt text");
    await userEvent.clear(words);
    await userEvent.type(words, "Tom");
    expect(said).toHaveBeenLastCalledWith("a\n![Tom](/uploads/2.png)");
    await userEvent.type(words, "{Enter}");
    expect(screen.queryByLabelText("Alt text")).toBeNull();
  });

  it("takes away a picture that can't be kept", async () => {
    const { text } = await open("a", {
      pictures: { show: (src) => src, upload: () => Promise.reject(new Error()) },
    });
    await chooseFile(() => userEvent.click(button("Image")), file);
    await waitFor(() => expect(text).toHaveTextContent(/^a$/));
  });

  it("has the app's buttons, keys and words", async () => {
    const ref = createRef<RichTextHandle>();
    const onSelect = vi.fn();
    const { said } = await open("a", {
      ref,
      tools: [{ id: "x", label: "Name somebody", icon: () => null, onSelect }],
      onKeyDown: (event) => {
        if (event.key === "Enter" && event.ctrlKey) event.preventDefault();
      },
    });
    await userEvent.click(button("Name somebody"));
    expect(onSelect).toHaveBeenCalled();
    await act(async () => ref.current?.insert(" **b**"));
    expect(said).toHaveBeenLastCalledWith("a**b**");
    let taken: boolean | undefined;
    await act(async () => {
      taken = editor.dispatchCommand(
        KEY_DOWN_COMMAND,
        new KeyboardEvent("keydown", { key: "Enter", ctrlKey: true, cancelable: true })
      );
    });
    expect(taken).toBe(true);
  });

  it("can be off for now, and says what is too long", async () => {
    const { text } = await open("abcd", { disabled: true, maxLength: 3 });
    expect(text).toHaveAttribute("contenteditable", "false");
    expect(button("Bold")).toBeDisabled();
    expect(text).toBeInvalid();
    expect(text).toHaveAccessibleDescription(/1 character too many/);
  });
});

it("makes a typed address one a link can go to", () => {
  expect(
    ["a.test", "localhost:80/a", "/a", "#a", "me@a.test", "tel:1", "https://a.test"].map(
      linkAddress
    )
  ).toEqual([
    "https://a.test",
    "https://localhost:80/a",
    "/a",
    "#a",
    "mailto:me@a.test",
    "tel:1",
    "https://a.test",
  ]);
  expect(["", "a", "a b.test", "https://", "data:a"].map(linkAddress)).toEqual(Array(5).fill(null));
});

describe("the Markdown view", () => {
  const MIXED = "**a**\n\n| b |\n|---|";
  const ALL = [...RICH_TEXT_FORMATS, ...MORE_FORMATS];
  const toggle = () => button("Edit as Markdown");
  const text = () => screen.getByRole("textbox", { name: "Notes" });
  const source = () => editor.read(() => $getRoot().getTextContent());
  /** Select from `start` to `end` of the Markdown. */
  const select = (start: number, end = start) =>
    update(() => {
      const held = $markdownNode();
      if (held) $selectSource(held, start, end);
    });
  const type = (words: string) =>
    update(() => {
      const selection = $getSelection();
      if ($isRangeSelection(selection)) selection.insertRawText(words);
    });
  const openRaw = async (value: string, props: Partial<RichTextProps> = {}) => {
    const opened = await open(value, { markdownView: true, formats: ALL, ...props });
    await userEvent.click(toggle());
    return opened;
  };

  it("is only there for who asks for it", async () => {
    await open("a");
    expect(screen.queryByRole("button", { name: "Edit as Markdown" })).toBeNull();
  });

  it("writes the Markdown, which the text then shows", async () => {
    const onBlur = vi.fn();
    const { said } = await open(MIXED, { markdownView: true, onBlur });
    expect(toggle()).toHaveAttribute("aria-pressed", "false");
    await userEvent.click(toggle());

    expect(source()).toBe(MIXED);
    expect(text()).toHaveAccessibleDescription("Shown to everyone.");
    expect(toggle()).toHaveAttribute("aria-pressed", "true");
    expect(said).not.toHaveBeenCalled();
    await type("\n\n_c_");
    expect(said).toHaveBeenLastCalledWith(`${MIXED}\n\n_c_`);

    said.mockClear();
    await userEvent.click(toggle());
    expect(screen.getByText("a").closest("strong")).not.toBeNull();
    expect(screen.getByText("c").closest("em")).not.toBeNull();
    expect(said).not.toHaveBeenCalled();
    expect(onBlur).not.toHaveBeenCalled();
  });

  it("has the toolbar's buttons and keys write marks", async () => {
    const { said } = await openRaw("one\ntwo");
    await select(0, 3);
    await userEvent.click(button("Bold"));
    expect(said).toHaveBeenLastCalledWith("**one**\ntwo");
    expect(button("Bold")).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(button("Bold"));
    expect(said).toHaveBeenLastCalledWith("one\ntwo");

    await select(0, 7);
    await userEvent.click(button("Bulleted list"));
    expect(said).toHaveBeenLastCalledWith("- one\n- two");
    expect(button("Bulleted list")).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(button("Checklist"));
    expect(said).toHaveBeenLastCalledWith("- [ ] one\n- [ ] two");

    await update(() => void $getRoot().selectEnd());
    await update(() => void editor.dispatchCommand(INSERT_PARAGRAPH_COMMAND, undefined));
    await type("three");
    expect(said).toHaveBeenLastCalledWith("- [ ] one\n- [ ] two\n- [ ] three");
  });

  it("has the text styles write marks", async () => {
    const { said } = await openRaw("one");
    await select(1);
    for (const [style, markdown] of [
      ["Heading 2", "## one"],
      ["Quote", "> one"],
      ["Code block", "```\none\n```"],
      ["Quote", "> one"],
      ["Normal text", "one"],
    ]) {
      await pickStyle(style);
      expect(said).toHaveBeenLastCalledWith(markdown);
      expect(textStyle()).toHaveAccessibleName(`Text style: ${style}`);
    }
  });

  it("links what is selected, and changes where a link goes", async () => {
    const { said } = await openRaw("see docs");
    await select(4, 8);
    await userEvent.click(button("Insert link"));
    await userEvent.type(screen.getByLabelText("Link address"), "a.test{Enter}");
    expect(said).toHaveBeenLastCalledWith("see [docs](https://a.test)");

    await select(6);
    await userEvent.click(button("Insert link"));
    expect(screen.getByLabelText("Link address")).toHaveValue("https://a.test");
    await userEvent.keyboard("{Escape}");
    await userEvent.click(button("Remove link"));
    expect(said).toHaveBeenLastCalledWith("see docs");
  });

  it("stays one block of Markdown when all of it is deleted", async () => {
    const { said } = await openRaw("a\n\nb");
    await update(() => void $getRoot().clear());
    expect(said).toHaveBeenLastCalledWith("");
    await type("# c");
    expect(said).toHaveBeenLastCalledWith("# c");
    expect(editor.read(() => $markdownNode()?.getTextContent())).toBe("# c");
  });

  it("hears the app's keys, and takes what it puts in", async () => {
    const ref = createRef<RichTextHandle>();
    const { said } = await openRaw("a", { ref });
    act(() => ref.current?.insert("**b**"));
    await waitFor(() => expect(said).toHaveBeenLastCalledWith("a**b**"));
    await paste({ "text/html": "<b>c</b>", "text/plain": "# c" });
    expect(said).toHaveBeenLastCalledWith("a**b**# c");
  });

  it("shows the Markdown as the app would have it, and says it as it is", async () => {
    const { said } = await openRaw("hi 4", {
      markdownView: {
        bar: <button type="button">Its own</button>,
        show: (markdown) => markdown.replace("4", "Ada"),
        read: (shown) => shown.replace("Ada", "4"),
      },
    });
    expect(source()).toBe("hi Ada");
    expect(button("Its own")).toBeInTheDocument();
    expect(said).not.toHaveBeenCalled();
    await type("!");
    expect(said).toHaveBeenLastCalledWith("hi 4!");
  });

  it("holds a picture's place until it is there", async () => {
    let keep: (address: string) => void = () => {};
    let lose: (error: Error) => void = () => {};
    const upload = () =>
      new Promise<string>((done, failed) => {
        keep = done;
        lose = failed;
      });
    const { said } = await openRaw("a", {
      pictures: { show: (address) => address, upload },
    });
    await paste({}, [new File(["x"], "cup.png", { type: "image/png" })]);

    expect(source()).toMatch(/^a!\[Uploading cup…\]\(uploading:\d+\)$/);
    expect(said).not.toHaveBeenCalled();
    expect(toggle()).toBeDisabled();
    await type(" b");
    expect(said).toHaveBeenLastCalledWith("a b");
    await act(async () => keep("/cup"));
    expect(said).toHaveBeenLastCalledWith("a![cup](/cup) b");
    expect(toggle()).toBeEnabled();

    await paste({}, [new File(["x"], "pot.png", { type: "image/png" })]);
    await act(async () => lose(new Error()));
    expect(source()).toBe("a![cup](/cup) b");
  });
});

describe("a table", () => {
  const TABLE = "| a | b |\n| --- | ---: |\n| 1 | 2 |";
  const cell = (words: string) =>
    update(() => {
      const found = $getRoot()
        .getAllTextNodes()
        .find((node) => node.getTextContent() === words);
      found?.selectEnd();
    });

  it("is drawn, and changed in its cells", async () => {
    const { said } = await open(TABLE, { formats: [...MORE_FORMATS, "bold"] });
    expect(screen.getAllByRole("row")).toHaveLength(2);
    expect(said).not.toHaveBeenCalled();
    await cell("1");
    await update(() => {
      const selection = $getSelection();
      if ($isRangeSelection(selection)) selection.insertText("|5");
    });
    expect(said).toHaveBeenLastCalledWith(TABLE.replace("1 ", "1\\|5 "));
  });

  it("gains and loses rows and columns from its button", async () => {
    const { said } = await open(TABLE, { formats: MORE_FORMATS });
    await cell("2");
    await userEvent.click(button("Table actions"));
    await userEvent.click(screen.getByRole("menuitem", { name: "Insert row below" }));
    await waitFor(() => expect(said).toHaveBeenLastCalledWith(`${TABLE}\n|  |  |`));

    await cell("a");
    await userEvent.click(button("Table actions"));
    await userEvent.click(screen.getByRole("menuitem", { name: "Delete column" }));
    await waitFor(() => expect(said).toHaveBeenLastCalledWith("| b |\n| ---: |\n| 2 |\n|  |"));
  });

  it("goes in from its button, in the text and in its Markdown", async () => {
    const { said } = await open("x", { formats: MORE_FORMATS, markdownView: true });
    const insert = async () => {
      await userEvent.click(button("Insert Table"));
      const grid = screen.getByRole("menuitem", { name: "1 × 1 table" });
      await act(async () => grid.focus());
      await userEvent.keyboard("{ArrowRight}{ArrowDown}{Enter}");
    };
    const made = "|  |  |\n| --- | --- |\n|  |  |";
    await update(() => void $getRoot().selectEnd());
    await insert();
    await waitFor(() => expect(said).toHaveBeenLastCalledWith(`x\n\n${made}`));

    await userEvent.click(button("Edit as Markdown"));
    await update(() => {
      const held = $markdownNode();
      if (held) $selectSource(held, 0);
    });
    await insert();
    await waitFor(() => expect(said).toHaveBeenLastCalledWith(`x\n\n${made}\n\n${made}`));
  });

  it("is kept of a pasted page, a line in each cell", async () => {
    const { said } = await open("", { formats: [...MORE_FORMATS, "bold"] });
    await paste({
      "text/html":
        '<table><tr><td>a</td><td align="center"><p>b</p><p>c</p></td></tr><tr><td colspan="2"><b>1|2</b></td></tr></table>',
    });
    expect(said).toHaveBeenLastCalledWith("| a | b c |\n| --- | :---: |\n| **1\\|2** |  |");
  });
});
