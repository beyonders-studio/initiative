import type { TextMatchTransformer } from "@lexical/markdown";
import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  $create,
  $getRoot,
  $getSelection,
  $isRangeSelection,
  DecoratorNode,
  defineExtension,
  INSERT_PARAGRAPH_COMMAND,
  type LexicalEditor,
  PASTE_COMMAND,
} from "lexical";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { Field } from "@/ui/field";

import { RichText, type RichTextProps } from "./rich-text";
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
const paste = (data: Record<string, string>) =>
  act(async () => {
    const event = new Event("paste", { cancelable: true });
    Object.assign(event, {
      clipboardData: { getData: (type: string) => data[type] ?? "", types: Object.keys(data) },
    });
    editor.update(() => void $getRoot().selectEnd());
    editor.dispatchCommand(PASTE_COMMAND, event as ClipboardEvent);
  });
const button = (name: string | RegExp) => screen.getByRole("button", { name });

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
    await userEvent.click(button(/^Text style/));
    await userEvent.click(screen.getByRole("menuitemradio", { name: "Heading 2" }));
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
    await userEvent.click(button(/^Text style/));
    await userEvent.keyboard("{Escape}");
    button("Bold").focus();
    button(/^Text style/).focus();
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
        <ul><li>Parent<ul><li>Child</li></ul>more</li><li>Next</li></ul>`,
    });
    expect(said).toHaveBeenLastCalledWith("First\n\\\nSecond\n\n- Parent\n  more\n- Child\n- Next");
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
    expect(screen.queryByRole("button", { name: /list|Text style/ })).toBeNull();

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
