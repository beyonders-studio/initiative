import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { readerCan } from "@/__tests__/factories/can";
import { buildFileSummary } from "@/__tests__/factories/file.factory";
import { buildUser, buildUserPublic } from "@/__tests__/factories/user.factory";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import type { ContentKind } from "@/api/generated/initiativeAPI.schemas";

const alice = buildUserPublic({ id: 101, display_name: "Alice" });
// The sender, signed in, and as the search lists them.
const me = buildUser({ id: 100 });
const meListed = buildUserPublic({ id: 100, display_name: "Me" });

// The initiative's people, searched on the server; the sender is among them.
const memberSearch = vi.hoisted(() => vi.fn());
vi.mock("@/hooks/useUsers", () => ({
  useMemberSearch: (scope: unknown, options: unknown) => {
    memberSearch(scope, options);
    return { data: { items: [meListed, alice] }, isFetching: false };
  },
}));

// Where the sender stands on what decides the thing, and the send itself.
const standing = vi.hoisted(() => ({ level: "owner" as string | null }));
const mutate = vi.hoisted(() => vi.fn());
vi.mock("@/hooks/useShareRequests", () => ({
  useShareStanding: () => ({
    data: { resource_type: "project", resource_id: 3, initiative_id: 5, level: standing.level },
  }),
  useSendTo: () => ({ mutate, isPending: false }),
}));

// An export downloads what it is sent rather than saving it.
vi.mock("@/lib/csv", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/csv")>()),
  downloadBlob: vi.fn(),
}));

// A widget is pictured as the page draws it, and stored like a pasted picture.
vi.mock("modern-screenshot", () => ({
  domToBlob: vi.fn(async () => new Blob(["png"], { type: "image/png" })),
}));
vi.mock("@/lib/attachmentUtils", () => ({
  uploadPastedImage: vi.fn(async () => "/uploads/1/widget.png"),
}));

import { SendToDialog } from "./SendTo";

const onOpenChange = vi.fn();

/** Mounts the dialog in a router, which the link it copies reads, and waits for it. */
const renderDialog = async (
  props: { kind: ContentKind; entityId: number },
  options: Parameters<typeof renderPage>[1] = {}
) => {
  renderPage(() => <SendToDialog open onOpenChange={onOpenChange} {...props} />, {
    auth: { user: me },
    ...options,
  });
  await screen.findByRole("dialog");
};

const pickAlice = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(await screen.findByRole("button", { name: "Alice" }));
};

describe("SendToDialog", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    standing.level = "owner";
  });

  it("sends to the people picked, letting them in at the rung chosen, with the note", async () => {
    const user = userEvent.setup();
    await renderDialog({ kind: "task", entityId: 7 });

    await pickAlice(user);
    await user.click(screen.getByRole("combobox", { name: "If someone can't open it yet" }));
    await user.click(await screen.findByRole("option", { name: "Edit" }));
    await user.type(screen.getByRole("textbox", { name: "Note" }), "For Thursday");
    await user.click(screen.getByRole("button", { name: "Send" }));

    expect(mutate).toHaveBeenCalledWith({
      kind: "task",
      entity_id: 7,
      user_ids: [101],
      note: "For Thursday",
      level: "write",
    });
    // The thing's initiative is whose people are offered, its most active
    // first, the sender left out.
    expect(memberSearch).toHaveBeenCalledWith(
      { type: "initiative", initiativeId: 5 },
      expect.objectContaining({ activeFirst: true })
    );
    expect(screen.queryByText("Me")).not.toBeInTheDocument();
  });

  it("lets nobody in for a sender who may not share it", async () => {
    standing.level = "read";
    const user = userEvent.setup();
    await renderDialog({ kind: "task", entityId: 7 });

    expect(
      screen.queryByRole("combobox", { name: "If someone can't open it yet" })
    ).not.toBeInTheDocument();
    await pickAlice(user);
    await user.click(screen.getByRole("button", { name: "Send" }));

    expect(mutate).toHaveBeenCalledWith(expect.objectContaining({ level: null, note: null }));
  });

  it("unpicks somebody picked again", async () => {
    const user = userEvent.setup();
    await renderDialog({ kind: "task", entityId: 7 });

    await pickAlice(user);
    expect(screen.getByRole("button", { name: "Alice" })).toHaveAttribute("aria-pressed", "true");
    await pickAlice(user);

    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  });

  it("exports in the format picked from its menu and closes, sending nothing", async () => {
    let exported = null as URLSearchParams | null;
    const content = {
      root: { type: "root", children: [{ type: "widget", widget: { id: "w1", type: "summary" } }] },
    };
    server.use(
      communityHttp.get("/files/:id", () =>
        HttpResponse.json({ ...buildFileSummary({ id: 12, name: "Minutes" }), content })
      ),
      communityHttp.get("/exports/file", ({ request }) => {
        exported = new URL(request.url).searchParams;
        return new HttpResponse("%PDF", { headers: { "Content-Type": "application/pdf" } });
      })
    );
    // The document's page behind the dialog, drawing its widget.
    const shown = document.createElement("div");
    shown.setAttribute("data-widget-id", "w1");
    document.body.append(shown);
    const user = userEvent.setup();
    await renderDialog({ kind: "file", entityId: 12 });

    await pickAlice(user);
    await user.click(await screen.findByRole("button", { name: "Export as…" }));
    await user.click(await screen.findByRole("menuitem", { name: "PDF document" }));

    await waitFor(() => expect(exported?.get("format")).toBe("pdf"));
    expect(JSON.parse(exported?.get("filters") ?? "")).toEqual({
      widgets: { pictures: { w1: "/uploads/1/widget.png" } },
    });
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(mutate).not.toHaveBeenCalled();
    shown.remove();
  });

  it("offers no export to a reader who may not", async () => {
    server.use(
      communityHttp.get("/files/:id", () =>
        HttpResponse.json(buildFileSummary({ id: 12, can: readerCan() }))
      )
    );
    await renderDialog({ kind: "file", entityId: 12 });

    await screen.findByRole("button", { name: "Copy link" });
    expect(screen.queryByRole("button", { name: "Export as…" })).not.toBeInTheDocument();
  });

  // A tool plug-in's row's link is a built-in item's.
  it.each<[ContentKind, number]>([
    ["task", 7],
    ["counter.tsjvtcm0s7gv2x" as ContentKind, 9],
  ])(
    "copies the link the bell opens to %s %i, on the server the app is signed in to",
    async (kind, entityId) => {
      const user = userEvent.setup();
      await renderDialog(
        { kind, entityId },
        {
          communities: { activeCommunityId: 4 },
          server: { getServerOrigin: () => "https://initiative.example.com" },
        }
      );

      await user.click(screen.getByRole("button", { name: "Copy link" }));

      expect(await navigator.clipboard.readText()).toBe(
        `https://initiative.example.com/c/4/go/${kind}/${entityId}`
      );
    }
  );
});
