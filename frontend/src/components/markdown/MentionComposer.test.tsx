import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { buildUserSummary } from "@/__tests__/factories";
import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";
import { typeRich } from "@/__tests__/helpers/richText";
import type { MentionChoice } from "@/components/mentions/MentionPopover";

import { MentionComposer } from "./MentionComposer";

// The picker's rows come from the roster and the search index; a test only
// needs to choose one, so it offers each kind of choice as a button.
vi.mock("@/components/mentions/MentionPopover", () => ({
  MentionPopover: ({ onSelect }: { onSelect: (choice: MentionChoice) => void }) => (
    <div onMouseDown={(event) => event.preventDefault()}>
      <button
        type="button"
        onClick={() =>
          onSelect({
            user: true,
            id: 4,
            label: "Ada",
            member: buildUserSummary({ id: 4, display_name: "Ada" }),
          })
        }
      >
        pick-person
      </button>
      <button type="button" onClick={() => onSelect({ user: false, create: "Roadmap" })}>
        pick-create
      </button>
    </div>
  ),
}));

vi.mock("@/components/references/CreateReferencedThingDialog", () => ({
  CreateReferencedThingDialog: ({
    name,
    onCreated,
  }: {
    name: string;
    onCreated: (made: { entityType: string; entityId: number; name: string }) => void;
  }) => (
    <button type="button" onClick={() => onCreated({ entityType: "project", entityId: 9, name })}>
      make-it
    </button>
  ),
}));

const Host = ({
  initial = "",
  onChange,
}: {
  initial?: string;
  onChange?: (value: string) => void;
}) => {
  const [value, setValue] = useState(initial);
  return (
    <>
      <MentionComposer
        value={value}
        onChange={(next) => {
          setValue(next);
          onChange?.(next);
        }}
        initiativeId={1}
        onUploadImage={() => Promise.reject(new Error())}
        aria-label="Comment"
      />
      <output data-testid="value">{value}</output>
    </>
  );
};

const field = () => screen.findByRole("textbox", { name: "Comment" });
const value = () => screen.getByTestId("value").textContent;

afterEach(() => localStorage.clear());

describe("the mention composer", () => {
  it("writes a chosen person in place of what was typed, without their name", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Host />);

    await typeRich(await field(), "ask @ad");
    await user.click(await screen.findByRole("button", { name: "pick-person" }));

    await waitFor(() => expect(value()).toBe("ask @[](4)"));
    await typeRich(await field(), "now");
    expect(value()).toBe("ask @[](4) now");
  });

  it("shows people by the name they go by now, and keeps every mention to the letter", async () => {
    server.use(
      http.get("*/api/v1/c/:communityId/users/search", () =>
        HttpResponse.json({
          items: [buildUserSummary({ id: 4, display_name: "Ada King" })],
          total: 1,
          page: 1,
          page_size: 100,
        })
      )
    );
    const onChange = vi.fn();
    const saved =
      "ask @[](4), @[Bo]() and (@[Cy](5)) of #task[Ship _it_](3) or #counter-group.tsjvtcm0s7gv2x[Votes](7)";
    renderWithProviders(<Host initial={saved} onChange={onChange} />);

    const box = await field();
    await waitFor(() => expect(box).toHaveTextContent("Ada King"));
    expect(box).toHaveTextContent("Bo");
    expect(box).toHaveTextContent("Ship _it_");
    expect(box).toHaveTextContent("Votes");
    expect(box).not.toHaveTextContent("](");
    expect(onChange).not.toHaveBeenCalled();

    await typeRich(box, "!");
    expect(onChange).toHaveBeenLastCalledWith(`${saved}!`);
  });

  it("leaves what only looks like a mention as it is", async () => {
    renderWithProviders(<Host initial={"a@[x](1) `@[](4)`"} />);
    const box = await field();
    expect(box).toHaveTextContent("a@x @[](4)");
    await typeRich(box, " b");
    expect(value()).toBe("a@[x](1) `@[](4)` b");
  });

  it("grows an address's link as the address is typed", async () => {
    renderWithProviders(<Host />);
    const box = await field();
    await typeRich(box, "see https://a.test/x_y?z=1 now");
    expect(box.querySelector("a")).toHaveTextContent(/^https:\/\/a\.test\/x_y\?z=1$/);
    expect(value()).toBe("see https://a.test/x_y?z=1 now");
  });

  it("puts a thing made from [[ where the [[ was, not at the end", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Host />);

    await typeRich(await field(), "see [[Roadmap");
    await user.click(await screen.findByRole("button", { name: "pick-create" }));
    await user.click(await screen.findByRole("button", { name: "make-it" }));

    await waitFor(() => expect(value()).toBe("see #project[Roadmap](9)"));
  });

  const raw = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(screen.getByRole("button", { name: "Edit as Markdown" }));
    return field();
  };

  it("names who is mentioned in the Markdown, and keeps them without", async () => {
    server.use(
      http.get("*/api/v1/c/:communityId/users/search", () =>
        HttpResponse.json({
          items: [buildUserSummary({ id: 4, display_name: "Ada King" })],
          total: 1,
          page: 1,
          page_size: 100,
        })
      )
    );
    const user = userEvent.setup();
    const onChange = vi.fn();
    renderWithProviders(<Host initial="hi @[](4) @[Cy](5)" onChange={onChange} />);
    await field();
    const box = await raw(user);
    await waitFor(() => expect(box).toHaveTextContent("hi @[Ada King](4) @[Cy](5)"));
    expect(onChange).not.toHaveBeenCalled();
    await typeRich(box, "!");
    expect(value()).toBe("hi @[](4) @[Cy](5)!");
  });

  it("picks in the Markdown view too, until that is turned off", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Host initial="hi" />);
    await field();
    const box = await raw(user);

    await typeRich(box, " @ad");
    await user.click(await screen.findByRole("button", { name: "pick-person" }));
    await waitFor(() => expect(value()).toBe("hi @[](4) "));
    expect(box).toHaveTextContent("hi @[Ada](4)");
    expect(screen.queryByRole("button", { name: "pick-person" })).toBeNull();

    await typeRich(box, "[[Roadmap");
    await user.click(await screen.findByRole("button", { name: "pick-create" }));
    await user.click(await screen.findByRole("button", { name: "make-it" }));
    await waitFor(() => expect(value()).toBe("hi @[](4) #project[Roadmap](9) "));

    const toggle = screen.getByRole("button", { name: "Mention picker", pressed: true });
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    await typeRich(box, "@ad");
    expect(value()).toMatch(/ @ad$/);
    expect(screen.queryByRole("button", { name: "pick-person" })).toBeNull();

    // Its own button still asks for it.
    await user.click(screen.getByRole("button", { name: "Add from Initiative" }));
    await user.click(await screen.findByRole("menuitem", { name: "Mention a member" }));
    expect(await screen.findByRole("button", { name: "pick-person" })).toBeInTheDocument();
  });
});
