import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { type ComponentProps, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { chooseFile } from "@/__tests__/helpers/chooseFile";
import { renderPage } from "@/__tests__/helpers/render";
import { pressRich, typeRich } from "@/__tests__/helpers/richText";
import type { FieldSaveKind } from "@/hooks/useFieldSave";
import { uploadPastedImage } from "@/lib/attachmentUtils";

import { DescriptionField } from "./DescriptionField";

vi.mock("@/lib/attachmentUtils", async (original) => ({
  ...(await original<typeof import("@/lib/attachmentUtils")>()),
  uploadPastedImage: vi.fn(),
}));

interface Thing {
  description: string | null;
}
type Patch = Partial<Thing> & { description_base?: string | null };

const patch = vi.fn<(communityId: number, id: number, patch: Patch) => Promise<Thing>>();
const KIND = {
  name: "thing",
  readKey: (_communityId: number, id: number) => ["thing", id],
  patch,
  lists: () => [],
  itself: () => [],
} as unknown as FieldSaveKind<Thing, Patch>;

const draw = (
  saved: string | null,
  props: Partial<ComponentProps<typeof DescriptionField<Thing, Patch>>> = {}
) => {
  patch.mockImplementation(async (_communityId, _id, sent) => ({
    description: sent.description ?? null,
  }));
  const Page = () => {
    const [value, setValue] = useState(saved);
    return (
      <DescriptionField
        kind={KIND}
        id={4}
        options={{ onSaved: (edit) => setValue(edit.shows.description ?? null) }}
        label="Description"
        htmlId="thing-description"
        value={value}
        readOnly={false}
        initiativeId={null}
        subject="task:4"
        leaving={{ current: false }}
        placeholder="Write"
        {...props}
      />
    );
  };
  renderPage(Page);
};

const drafts = () => Object.keys(localStorage).filter((key) => key.includes("-draft:"));
const editButton = () => screen.findByRole("button", { name: "Edit Description" });
const box = () => screen.findByRole("textbox", { name: "Description" });
const press = async (key: string, init?: KeyboardEventInit) => pressRich(await box(), key, init);

afterEach(() => {
  localStorage.clear();
  patch.mockReset();
});

describe("a description", () => {
  it("is read until it is edited, and opening it to edit makes no draft", async () => {
    const user = userEvent.setup();
    draw("* one\n* **two**\n\n| a |\n|---|");

    expect((await screen.findByText("two")).tagName).toBe("STRONG");
    expect(screen.queryByRole("textbox")).toBeNull();
    await user.click(await editButton());
    // jsdom gives an editable box no focus of its own.
    await typeRich(await box(), "");

    expect(drafts()).toEqual([]);
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    // Nothing was changed, so Escape has nothing to ask about.
    await press("Escape");
    await waitFor(async () => expect(await editButton()).toHaveFocus());
  });

  it("opens where its text is pressed, but not on a link in it", async () => {
    draw("words [a link](/x)");
    fireEvent.click(await screen.findByRole("link", { name: "a link" }));
    expect(screen.queryByRole("textbox")).toBeNull();
    fireEvent.click(screen.getByText(/words/));
    expect(await box()).toBeInTheDocument();
  });

  it("ticks a box without opening, as a draft that Save keeps", async () => {
    const user = userEvent.setup();
    draw("- [ ] milk");

    await user.click(await screen.findByRole("checkbox"));
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(drafts()).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(patch).toHaveBeenCalledWith(expect.anything(), 4, {
        description: "- [x] milk",
        description_base: "- [ ] milk",
      })
    );
    await waitFor(() => expect(drafts()).toEqual([]));
  });

  it("saves from the keyboard, and is read again", async () => {
    const user = userEvent.setup();
    draw("one");
    await user.click(await editButton());
    await typeRich(await box(), " two");
    await press("Enter", { ctrlKey: true });

    await waitFor(() => expect(patch).toHaveBeenCalledTimes(1));
    expect(patch.mock.calls[0][2]).toEqual({ description: "one two", description_base: "one" });
    await editButton();
    expect(screen.getByText("one two")).toBeInTheDocument();
  });

  it("can be saved after it is left with a picture on its way", async () => {
    vi.mocked(uploadPastedImage).mockReturnValue(new Promise(() => {}));
    const user = userEvent.setup();
    draw("one");
    await user.click(await editButton());
    await typeRich(await box(), " two");
    await chooseFile(
      () => user.click(screen.getByRole("button", { name: "Image" })),
      new File(["x"], "shot.png", { type: "image/png" })
    );
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(await screen.findByRole("button", { name: "Discard" }));

    await user.click(await editButton());
    await typeRich(await box(), " three");
    expect(screen.getByRole("button", { name: "Save" })).toBeEnabled();
  });

  it("isn't saved while it is longer than it may be", async () => {
    draw(null, { maxLength: 3 });
    await typeRich(await box(), "four");
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    await press("Enter", { ctrlKey: true });
    expect(patch).not.toHaveBeenCalled();
    expect(await box()).toHaveAttribute("aria-invalid", "true");
  });

  it("asks before a changed one is given up", async () => {
    const user = userEvent.setup();
    draw("one");
    await user.click(await editButton());
    await typeRich(await box(), " two");
    await press("Escape");
    await user.click(await screen.findByRole("button", { name: "Discard" }));

    await editButton();
    expect(screen.getByText("one")).toBeInTheDocument();
    expect(drafts()).toEqual([]);
    expect(patch).not.toHaveBeenCalled();
  });

  it("is written straight into while it is empty", async () => {
    draw(null);
    await typeRich(await box(), "New");
    expect(await box()).toHaveTextContent("New");
    expect(drafts()).toHaveLength(1);
  });

  it("shows one written for the reader, and takes it back", async () => {
    const user = userEvent.setup();
    draw("Mine", { suggest: { label: "Suggest", run: async () => "Theirs" } });

    await user.click(await screen.findByRole("button", { name: "Suggest" }));
    expect(await screen.findByText("Theirs")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Undo suggestion" }));
    expect(await screen.findByText("Mine")).toBeInTheDocument();
    expect(drafts()).toEqual([]);
  });
});
