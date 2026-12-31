/**
 * The template picker on the new-file dialog, and what it says of a pasted
 * smart link.
 *
 * It is backed by the community lookup, which matches words — and before anything
 * is typed there are none, so the picker opened on "No templates available" in
 * a community with plenty of them. What it opens on now is the recent list,
 * asked for blueprints, which is the only way it can say that templates exist
 * at all.
 */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { buildFileSummary, buildSearchSuggestion } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import { FileType, Tool } from "@/api/generated/initiativeAPI.schemas";

import { CreateFileDialog } from "./CreateFileDialog";

const page = () => () => <CreateFileDialog open onOpenChange={() => {}} initiativeId={7} />;

describe("CreateFileDialog", () => {
  it("offers templates before anything is typed", async () => {
    const asked: URL[] = [];
    server.use(
      communityHttp.get("/search/recent", ({ request }) => {
        asked.push(new URL(request.url));
        return HttpResponse.json({
          items: [
            buildSearchSuggestion({
              entity_type: "file",
              tool: Tool.file,
              title: "Session prep",
              initiative_id: 7,
            }),
          ],
        });
      })
    );

    renderPage(page());

    await userEvent.click(await screen.findByRole("combobox", { name: /start from template/i }));
    expect(await screen.findByText("Session prep")).toBeInTheDocument();

    // Narrowed the same way typing would narrow it, so the list it opens on
    // can hold nothing its own search would refuse to find.
    await waitFor(() => expect(asked.length).toBeGreaterThan(0));
    expect(asked[0].searchParams.get("is_template")).toBe("true");
    expect(asked[0].searchParams.getAll("types")).toEqual(["file"]);
  });

  it("makes a file of the type picked above the title", async () => {
    const sent: unknown[] = [];
    server.use(
      communityHttp.post("/files", async ({ request }) => {
        sent.push(await request.json());
        return HttpResponse.json(buildFileSummary({ file_type: FileType.sheet }), { status: 201 });
      })
    );
    renderPage(page());

    const types = await screen.findByRole("radiogroup", { name: "File type" });
    const title = screen.getByRole("textbox", { name: "Title" });
    expect(types.compareDocumentPosition(title)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(screen.getByRole("radio", { name: "Text document" })).toBeChecked();

    await userEvent.click(screen.getByRole("radio", { name: "Spreadsheet" }));
    expect(screen.getByRole("radio", { name: "Spreadsheet" })).toBeChecked();
    await userEvent.type(title, "Budget");
    await userEvent.click(screen.getByRole("button", { name: "Create file" }));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ name: "Budget", file_type: FileType.sheet });
  });

  it("asks for a file type only of a new file", async () => {
    renderPage(page());

    await userEvent.click(await screen.findByRole("tab", { name: /upload/i }));
    expect(screen.queryByRole("radiogroup", { name: "File type" })).not.toBeInTheDocument();
  });

  it("names a site it knows that opens in a new tab, rather than calling it unknown", async () => {
    renderPage(page());

    await userEvent.click(await screen.findByRole("tab", { name: /smart link/i }));
    await userEvent.type(
      screen.getByRole("textbox", { name: "URL" }),
      "https://ourclinic.janeapp.com/"
    );

    expect(
      await screen.findByText("Detected: Jane. It opens in a new tab when viewed.")
    ).toBeInTheDocument();
    expect(screen.queryByText(/unknown provider/i)).not.toBeInTheDocument();
  });

  it("sends many files and a folder to the page's queue, with their sharing and links", async () => {
    const queue = vi.fn();
    const dropped = [
      { file: new File(["a"], "beach.jpg"), folders: ["Trip"] },
      { file: new File(["b"], "notes.pdf"), folders: [] },
    ];
    renderPage(() => (
      <CreateFileDialog
        open
        onOpenChange={() => {}}
        initiativeId={7}
        folder={{ id: 4, name: "Holiday" }}
        links={[{ type: "project", id: 3, title: "Launch" }]}
        initialFiles={dropped}
        queue={queue}
      />
    ));

    expect(await screen.findByText("2 files")).toBeInTheDocument();
    expect(screen.getByText("From the folder Trip")).toBeInTheDocument();
    // Each file is named after itself.
    expect(screen.queryByRole("textbox", { name: "Title" })).not.toBeInTheDocument();
    // What it is attached to is an advanced option, folded away at first.
    expect(screen.queryByText("Launch")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Advanced options" }));
    expect(screen.getByText("Launch")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Upload 2 files" }));

    expect(queue).toHaveBeenCalledWith({
      initiativeId: 7,
      files: dropped,
      folderId: 4,
      grants: [{ all_initiative_members: true, level: "read" }],
      links: [{ type: "project", id: 3, title: "Launch" }],
      collection: undefined,
      name: undefined,
    });
  });
});
