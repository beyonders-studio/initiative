/** The comment field with the mention picker itself, which the field's other
 *  tests stand in for. */
import { screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";
import { pressRich, typeRich } from "@/__tests__/helpers/richText";

import { CommentInput } from "./CommentInput";

const sent = vi.fn();
const cancelled = vi.fn();
const field = () => screen.findByRole("textbox", { name: "Share feedback or ask a question..." });

const Host = () => {
  const [value, setValue] = useState("");
  return (
    <CommentInput
      initiativeId={1}
      value={value}
      onChange={setValue}
      onSubmit={sent}
      onCancel={cancelled}
    />
  );
};

describe("a comment with a name nobody has in it", () => {
  beforeEach(async () => {
    vi.clearAllMocks();
    server.use(
      http.get("*/api/v1/c/:communityId/users/search", () =>
        HttpResponse.json({ items: [], total: 0, page: 1, page_size: 8 })
      )
    );
    renderWithProviders(<Host />);
    await typeRich(await field(), "ask @Mary");
    await waitFor(() => expect(screen.getByText("No one by that name")).toBeInTheDocument());
    await typeRich(await field(), " whether");
    await waitFor(() => expect(screen.queryByText("No one by that name")).toBeNull());
  });

  it("is sent from the keyboard", async () => {
    await pressRich(await field(), "Enter", { ctrlKey: true });
    expect(sent).toHaveBeenCalledExactlyOnceWith("ask @Mary whether");
  });

  it("is cancelled by the first Escape", async () => {
    await pressRich(await field(), "Escape");
    expect(cancelled).toHaveBeenCalledTimes(1);
  });
});
