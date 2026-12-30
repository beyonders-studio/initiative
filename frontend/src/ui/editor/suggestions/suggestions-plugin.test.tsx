import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { SerializedEditorState } from "lexical";
import { describe, expect, it, vi } from "vitest";

import { renderPage } from "@/__tests__/helpers/render";
import { Editor } from "@/ui/editor/editor";
import { SuggestionMargin } from "@/ui/editor/suggestions/suggestion-margin";

const text = (words: string, suggested?: string) => ({
  type: "text",
  version: 1,
  detail: 0,
  format: 0,
  mode: "normal",
  style: "",
  text: words,
  ...(suggested
    ? { $: { suggestion: { id: suggested, kind: "insert", by: 9, at: "2026-12-01T00:00:00Z" } } }
    : {}),
});

/** One paragraph of `words`, a run of them suggested. */
const paragraphOf = (...words: ReturnType<typeof text>[]) =>
  ({
    root: {
      type: "root",
      version: 1,
      direction: null,
      format: "",
      indent: 0,
      children: [
        {
          type: "paragraph",
          version: 1,
          direction: null,
          format: "",
          indent: 0,
          textFormat: 0,
          textStyle: "",
          children: words,
        },
      ],
    },
  }) as unknown as SerializedEditorState;

const PLAIN = paragraphOf(text("Hi"));
const SUGGESTED = paragraphOf(text("Hi"), text(" there", "s1"));

/** The editable text, once it has drawn `words`. */
const drawn = (words: string) =>
  waitFor(() => {
    const element = document.querySelector<HTMLElement>("[contenteditable]");
    if (!element?.textContent?.includes(words)) throw new Error("the editor has not rendered");
    return element;
  });

const SHOW = { name: "Show suggestions" };

/** A writer's suggestions, in the mode the page has the document in. */
const writing = (mode: "editing" | "viewing" = "editing") => ({
  by: 1,
  canSuggest: false,
  mode,
  onModeChange: vi.fn(),
});

describe("the suggestion modes", () => {
  it("reads the document in Viewing with nothing on hand to change it", async () => {
    const user = userEvent.setup();
    const suggestions = writing();
    renderPage(() => <Editor editorSerializedState={SUGGESTED} suggestions={suggestions} />);
    const content = await drawn("Hi");
    const insert = { name: "Insert" };
    expect(await screen.findByRole("tab", insert)).toBeInTheDocument();
    expect(screen.queryByRole("button", SHOW)).toBeNull();

    await user.click(screen.getByRole("button", { name: "Mode: Editing" }));
    await user.click(await screen.findByRole("menuitemradio", { name: /^Viewing/ }));
    // The page hears it, to keep it for the next time it is opened.
    expect(suggestions.onModeChange).toHaveBeenCalledWith("viewing");

    await waitFor(() => expect(content).toHaveAttribute("contenteditable", "false"));
    expect(screen.queryByRole("tab", insert)).toBeNull();
    // Viewing starts without the suggestions, and shows them when asked.
    expect(content).toHaveClass("suggestions-hidden");
    await user.click(await screen.findByRole("tab", { name: "Review" }));
    expect(screen.getByRole("button", { name: "Accept" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Suggestions" }));
    expect(content).not.toHaveClass("suggestions-hidden");
  });

  it("walks the suggestions from Review, and settles the one picked", async () => {
    const user = userEvent.setup();
    const document = paragraphOf(
      text("Hi"),
      text(" there", "s1"),
      text(" old"),
      text(" friend", "s2")
    );
    renderPage(() => <Editor editorSerializedState={document} suggestions={writing()} />);
    const content = await drawn("Hi there old friend");
    const picked = () =>
      [...content.querySelectorAll(".suggestion-chosen")].map((each) => each.textContent);

    await user.click(await screen.findByRole("tab", { name: "Review" }));
    const press = (name: string) => user.click(screen.getByRole("button", { name }));
    expect(screen.getByRole("button", { name: "Accept" })).toBeDisabled();

    await press("Next suggestion");
    await waitFor(() => expect(picked()).toEqual([" there"]));
    await press("Next suggestion");
    await waitFor(() => expect(picked()).toEqual([" friend"]));
    // Past the last is the first again.
    await press("Next suggestion");
    await waitFor(() => expect(picked()).toEqual([" there"]));
    await press("Previous suggestion");
    await waitFor(() => expect(picked()).toEqual([" friend"]));

    // Settling one picks the one after it.
    await press("Reject");
    await waitFor(() => expect(content).toHaveTextContent(/^Hi there old$/));
    await waitFor(() => expect(picked()).toEqual([" there"]));
    await press("Accept");
    await waitFor(() => expect(content.querySelector(".suggestion")).toBeNull());
    expect(content).toHaveTextContent(/^Hi there old$/);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Next suggestion" })).toBeDisabled()
    );
  });

  it("walks to a comment whose words went, opening its card where there is no margin", async () => {
    const user = userEvent.setup();
    const comments = new Map([["c1", { quote: "gone words", resolved: false, settles: true }]]);
    renderPage(() => (
      <Editor
        editorSerializedState={PLAIN}
        suggestions={writing()}
        aside={(row) => <SuggestionMargin row={row} wordComments={comments} person={() => null} />}
      />
    ));
    await drawn("Hi");
    await user.click(await screen.findByRole("tab", { name: "Review" }));
    expect(screen.queryByText("“gone words”")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Next comment" }));
    expect(await screen.findByRole("dialog")).toHaveTextContent("gone words");
  });

  it("keeps the symbols on Insert while suggesting, being words", async () => {
    const user = userEvent.setup();
    const suggestions = { ...writing(), canSuggest: true, mode: "suggesting" as const };
    renderPage(() => <Editor editorSerializedState={SUGGESTED} suggestions={suggestions} />);
    await drawn("Hi");

    await user.click(await screen.findByRole("tab", { name: "Insert" }));
    expect(screen.getByRole("button", { name: "Symbol" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Shapes" })).toBeNull();
  });

  it("opens in the mode the page has it in, and names it", async () => {
    renderPage(() => <Editor editorSerializedState={SUGGESTED} suggestions={writing("viewing")} />);
    const content = await drawn("Hi");
    await waitFor(() => expect(content).toHaveAttribute("contenteditable", "false"));
    expect(screen.getByRole("button", { name: "Mode: Viewing" })).toHaveTextContent("Viewing");
  });

  it("lets a reader show the suggestions there are", async () => {
    const user = userEvent.setup();
    renderPage(() => (
      <Editor
        editorSerializedState={SUGGESTED}
        readOnly
        showToolbar={false}
        suggestions={writing()}
      />
    ));
    const content = await drawn("Hi");
    expect(content).toHaveClass("suggestions-hidden");
    expect(screen.queryByRole("button", { name: /^Mode:/ })).toBeNull();

    await user.click(await screen.findByRole("button", SHOW));

    expect(content).not.toHaveClass("suggestions-hidden");
  });

  it("gives a reader no toolbar where there is nothing to show", async () => {
    renderPage(() => (
      <Editor editorSerializedState={PLAIN} readOnly showToolbar={false} suggestions={writing()} />
    ));
    await drawn("Hi");
    expect(screen.queryByRole("toolbar")).toBeNull();
  });

  it("offers Markdown source only while the document holds no suggestions", async () => {
    const user = userEvent.setup();
    const markdown = async () => {
      await user.click(screen.getByRole("menuitem", { name: "View" }));
      (await screen.findByRole("menuitem", { name: /^Layout/ })).focus();
      await user.keyboard("{ArrowRight}");
      return screen.findByRole("menuitemradio", { name: "Markdown source" });
    };
    const { unmount } = renderPage(() => (
      <Editor editorSerializedState={SUGGESTED} suggestions={writing()} />
    ));
    await drawn("Hi there");
    expect(await markdown()).toHaveAttribute("aria-disabled", "true");
    unmount();

    renderPage(() => <Editor editorSerializedState={PLAIN} suggestions={writing()} />);
    await drawn("Hi");
    expect(await markdown()).not.toHaveAttribute("aria-disabled");
  });
});
