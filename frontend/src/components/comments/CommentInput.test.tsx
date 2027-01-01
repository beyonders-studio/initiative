import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { $getRoot } from "lexical";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { chooseFile } from "@/__tests__/helpers/chooseFile";
import { renderWithProviders } from "@/__tests__/helpers/render";
import { editorOf, pressRich, typeRich } from "@/__tests__/helpers/richText";
import { uploadPastedImage } from "@/lib/attachmentUtils";

import { CommentInput } from "./CommentInput";

vi.mock("@/components/mentions/MentionPopover", () => ({ MentionPopover: () => <p>picker</p> }));
vi.mock("@/lib/attachmentUtils", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/attachmentUtils")>()),
  uploadPastedImage: vi.fn(),
  discardPastedImage: vi.fn(() => Promise.resolve()),
}));

const sent = vi.fn();
const cancelled = vi.fn();

/** The field is controlled, so a test drives it through its owner's state. */
const Host = ({ initial = "" }: { initial?: string }) => {
  const [value, setValue] = useState(initial);
  return (
    <>
      <CommentInput
        initiativeId={1}
        value={value}
        onChange={setValue}
        onSubmit={sent}
        onCancel={cancelled}
      />
      <output data-testid="value">{value}</output>
    </>
  );
};

const field = () => screen.findByRole("textbox", { name: "Share feedback or ask a question..." });
const value = () => screen.getByTestId("value").textContent;
const press = async (key: string, init?: KeyboardEventInit) => pressRich(await field(), key, init);

describe("the comment field", () => {
  it("looks as it will read once posted, and changes nothing by opening", async () => {
    renderWithProviders(<Host initial={"Ship **now**\n\n- [ ] a\n  - b\n\n> c"} />);
    await field();

    expect(screen.getByText("now").closest("strong")).not.toBeNull();
    expect(screen.getByRole("checkbox")).toHaveAttribute("aria-checked", "false");
    expect(value()).toBe("Ship **now**\n\n- [ ] a\n  - b\n\n> c");
  });

  it("writes a mention trigger from the toolbar, at a word boundary, and opens the picker", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Host initial="ask" />);
    const box = await field();
    await typeRich(box, "");

    await user.click(screen.getByRole("button", { name: "Add from Initiative" }));
    await user.click(await screen.findByRole("menuitem", { name: "Mention someone" }));

    await waitFor(() => expect(value()).toBe("ask @"));
    expect(await screen.findByText("picker")).toBeInTheDocument();

    // The picker has Escape first, and the comment isn't sent from under it.
    await press("Enter", { ctrlKey: true });
    expect(sent).not.toHaveBeenCalled();
    await press("Escape");
    expect(screen.queryByText("picker")).toBeNull();
    expect(cancelled).not.toHaveBeenCalled();
    await press("Escape");
    expect(cancelled).toHaveBeenCalledTimes(1);
  });

  it("is sent from the keyboard", async () => {
    renderWithProviders(<Host initial=" done " />);
    await field();
    await press("Enter", { ctrlKey: true });
    expect(sent).toHaveBeenCalledWith("done");
  });

  it("waits for a picture on its way", async () => {
    let keep: (address: string) => void = () => {};
    vi.mocked(uploadPastedImage).mockReturnValue(new Promise((done) => (keep = done)));
    renderWithProviders(<Host initial="See:" />);
    const box = await field();
    act(() => editorOf(box).update(() => void $getRoot().selectEnd(), { discrete: true }));

    await chooseFile(
      async () => {
        await userEvent.click(screen.getByRole("button", { name: "Image" }));
        await userEvent.click(screen.getByRole("menuitem", { name: "My computer" }));
      },
      new File(["x"], "shot.png", { type: "image/png" })
    );
    expect(screen.getByRole("button", { name: "Post Comment" })).toBeDisabled();
    await act(async () => keep("/uploads/9/a.png"));

    await waitFor(() => expect(value()).toBe("See:\n![shot](/uploads/9/a.png)"));
    expect(screen.getByRole("button", { name: "Post Comment" })).toBeEnabled();
  });
});
