/**
 * The box tickets are written in: the camera that takes a picture of the
 * page behind it, and the editor a picture opens in.
 */
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { buildUser } from "@/__tests__/factories";
import { renderWithProviders } from "@/__tests__/helpers/render";

const drawn = () => ({
  svg: document.createElementNS("http://www.w3.org/2000/svg", "svg"),
  width: 800,
  height: 600,
});
const pictureOf = vi.hoisted(() => vi.fn());
const pictureThePage = vi.hoisted(() => vi.fn(async () => drawn()));

vi.mock("@/lib/pagePicture", async () => {
  const actual = await vi.importActual<typeof import("@/lib/pagePicture")>("@/lib/pagePicture");
  return {
    ...actual,
    loadedPeople: () => new Map(),
    pictureThePage,
    pictureOf,
    // jsdom loads no pictures: the page's is there at once.
    svgImage: async () => new Image(),
  };
});

vi.mock("@/lib/mascotToast", () => ({
  toast: Object.assign(vi.fn(), { dismiss: vi.fn(), error: vi.fn() }),
}));

// jsdom has no canvas to paint on: the picture made is a stand-in file.
vi.mock("@/components/tickets/PictureEditor", async () => {
  const actual = await vi.importActual<typeof import("./PictureEditor")>("./PictureEditor");
  return {
    ...actual,
    makePicture: async (_session: unknown, _size: unknown, name: string) =>
      new File(["png"], `${name}.png`, { type: "image/png" }),
  };
});

import { TicketComposer, usePictureAside } from "./TicketComposer";

const POLICY = { max_files: 3, max_bytes: 10_000, types: ["image/png", "image/jpeg"] };

const box = (props: Partial<React.ComponentProps<typeof TicketComposer>> = {}) =>
  renderWithProviders(
    <TicketComposer
      aria-label="What's going on?"
      value=""
      onChange={() => {}}
      policy={POLICY}
      files={[]}
      onFilesChange={() => {}}
      {...props}
    />,
    { auth: { user: buildUser() } }
  );

describe("TicketComposer", () => {
  it.each([true, false])(
    "takes a picture of the page, hiding the people on it: %s",
    async (hidePeople) => {
      box({ pagePicture: { hidePeople } });
      const user = userEvent.setup();

      await user.click(screen.getByRole("button", { name: "Picture this page" }));

      expect(
        await screen.findByRole("dialog", { name: "Picture of this page" })
      ).toBeInTheDocument();
      expect(screen.getByRole("switch", { name: "Hide people" }).getAttribute("aria-checked")).toBe(
        String(hidePeople)
      );
      expect(screen.getByRole("button", { name: "Attach picture" })).toBeInTheDocument();
    }
  );

  it("retakes the page after a few seconds, and opens the new picture", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      box({ pagePicture: { hidePeople: true } });
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      await user.click(screen.getByRole("button", { name: "Picture this page" }));
      await screen.findByRole("dialog", { name: "Picture of this page" });

      await user.click(screen.getByRole("button", { name: "Retake in 5 seconds" }));
      expect(screen.queryByRole("dialog")).toBeNull();

      await act(() => vi.advanceTimersByTimeAsync(5000));
      expect(
        await screen.findByRole("dialog", { name: "Picture of this page" })
      ).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it.each([
    ["replaces it", true],
    ["leaves it where the new picture fails", false],
  ])("retakes a report's picture: %s, and pictures its thing once", async (_, captured) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    pictureOf.mockClear().mockResolvedValue(drawn());
    if (!captured) pictureThePage.mockRejectedValueOnce(new Error("not drawn"));
    // jsdom has no canvas: Done paints on one that draws nothing.
    const context = vi
      .spyOn(HTMLCanvasElement.prototype, "getContext")
      .mockReturnValue(new Proxy({}, { get: () => () => {}, set: () => true }) as never);
    const blob = vi
      .spyOn(HTMLCanvasElement.prototype, "toBlob")
      .mockImplementation((done: BlobCallback) => done(new Blob(["png"])));
    const thing = document.createElement("article");
    document.body.append(thing);
    const changes: File[][] = [];
    // The report's panel, which closes while the page is set up; its draft
    // outlives it.
    const Report = () => {
      const [files, setFiles] = useState<File[]>([]);
      const change = (next: File[]) => {
        changes.push(next);
        setFiles(next);
      };
      return usePictureAside() ? null : (
        <TicketComposer
          aria-label="What's going on?"
          value=""
          onChange={() => {}}
          policy={POLICY}
          files={files}
          onFilesChange={change}
          pagePicture={{ hidePeople: false, takenOf: thing }}
        />
      );
    };
    try {
      renderWithProviders(<Report />, { auth: { user: buildUser() } });
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      await user.click(
        await screen.findByRole("button", { name: "Edit Picture of this page.png" })
      );
      await user.click(await screen.findByRole("button", { name: "Retake in 5 seconds" }));
      expect(screen.queryByRole("textbox")).toBeNull();

      await act(() => vi.advanceTimersByTimeAsync(5000));
      if (captured) await user.click(await screen.findByRole("button", { name: "Done" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

      expect(screen.getByRole("textbox", { name: "What's going on?" })).toBeInTheDocument();
      expect(pictureOf).toHaveBeenCalledTimes(1);
      const [opening] = changes[0];
      expect(changes.at(-1)).toHaveLength(1);
      expect(changes.at(-1)?.[0] === opening).toBe(!captured);
    } finally {
      vi.useRealTimers();
      thing.remove();
      context.mockRestore();
      blob.mockRestore();
    }
  });

  it("keeps Enter in the editor from sending what the box is in", async () => {
    const send = vi.fn();
    renderWithProviders(
      <div onKeyDown={send}>
        <TicketComposer
          aria-label="What's going on?"
          value=""
          onChange={() => {}}
          policy={POLICY}
          files={[]}
          onFilesChange={() => {}}
          pagePicture={{ hidePeople: true }}
        />
      </div>,
      { auth: { user: buildUser() } }
    );
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Picture this page" }));
    await screen.findByRole("dialog", { name: "Picture of this page" });

    screen.getByRole("application").focus();
    await user.keyboard("{Control>}{Enter}{/Control}");

    expect(send).not.toHaveBeenCalledWith(expect.objectContaining({ key: "Enter" }));
  });

  it("takes a picture of the thing as it opens, when asked, and attaches it", async () => {
    pictureOf.mockResolvedValue(drawn());
    const thing = document.createElement("article");
    document.body.append(thing);
    const onFilesChange = vi.fn();
    box({ pagePicture: { hidePeople: false, takenOf: thing }, onFilesChange });

    await waitFor(() => expect(onFilesChange).toHaveBeenCalledTimes(1));
    expect(pictureOf).toHaveBeenCalledWith(thing);
    expect(onFilesChange.mock.calls[0][0].map((file: File) => file.name)).toEqual([
      "Picture of this page.png",
    ]);
    // Attached as it is: the editor opens only when asked.
    expect(screen.queryByRole("dialog")).toBeNull();
    thing.remove();
  });

  it("offers no picture of the page where the box is not over one", () => {
    box();
    expect(screen.queryByRole("button", { name: "Picture this page" })).toBeNull();
    expect(screen.getByRole("button", { name: "Attach files" })).toBeInTheDocument();
  });

  it("opens an attached picture in the editor, which keeps nothing the file carried", async () => {
    const shot = new File(["png"], "shot.png", { type: "image/png" });
    box({ files: [shot] });
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Edit shot.png" }));

    expect(await screen.findByRole("dialog", { name: "shot.png" })).toBeInTheDocument();
    expect(screen.getByText(/draws a fresh copy/)).toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: "Hide people" })).toBeNull();
    expect(screen.getByRole("button", { name: "Done" })).toBeInTheDocument();
  });
});
