import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { buildRevision, buildTag, buildTagSummary, buildUser } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { tagsHandler } from "@/__tests__/helpers/handlers/tag.handlers";
import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";
import { PropertyType, type RevisionRead } from "@/api/generated/initiativeAPI.schemas";
import { activityLastVisitKey } from "@/lib/activityLastVisit";
import { setItem } from "@/lib/storage";
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from "@/ui/dropdown-menu";

import { textOf } from "./bodies";
import type { BodyHistory } from "./VersionBody";
import { useVersionHistoryMenu, type VersionHistoryProps } from "./VersionHistory";

const FILE = 7;

/** Hours after eight on the first of November. */
const at = (hours: number) => new Date(Date.UTC(2026, 10, 1, 8 + hours)).toISOString();

const doc = (text: string) => ({
  root: { type: "root", children: [{ type: "paragraph", children: [{ type: "text", text }] }] },
});

/** A file renamed at ten, its text saved at nine and at eight, a version
 *  each; the community made them, so nobody is looked up. */
const REVISIONS: RevisionRead[] = [
  buildRevision({ id: 30, occurred_at: at(2), editors: [], changes: { name: ["Old", "New"] } }),
  buildRevision({
    id: 20,
    occurred_at: at(1),
    editors: [],
    source: "files",
    action: "edited",
    changes: null,
  }),
  buildRevision({
    id: 10,
    occurred_at: at(0),
    editors: [],
    source: "files",
    action: "edited",
    changes: null,
  }),
];

const BODIES: Record<string, unknown> = { 20: doc("Second draft"), 10: doc("First draft") };

const serve = (revisions: RevisionRead[] = REVISIONS) =>
  server.use(
    communityHttp.get(`/history/file/${FILE}`, () =>
      HttpResponse.json({ items: revisions, next_cursor: null })
    ),
    communityHttp.get(`/history/file/${FILE}/:revision/body`, ({ params }) =>
      HttpResponse.json({ content: BODIES[String(params.revision)] })
    )
  );

const Page = (props: Omit<VersionHistoryProps, "kind" | "item"> & Partial<VersionHistoryProps>) => {
  const history = useVersionHistoryMenu({
    kind: "file",
    item: { id: FILE },
    canEdit: true,
    ...props,
  });
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger>Item menu</DropdownMenuTrigger>
        <DropdownMenuContent>{history.item}</DropdownMenuContent>
      </DropdownMenu>
      {history.sheet}
      {history.notice}
      <div data-testid="page">{history.view ?? "The live body"}</div>
      <p data-testid="upload">{history.upload ?? "current upload"}</p>
    </>
  );
};

const documentBody = (overrides: Partial<BodyHistory> = {}): BodyHistory => ({
  kind: "document",
  current: doc("Second draft"),
  draw: (content) => <p>Drawn: {textOf((content as { root: unknown }).root)}</p>,
  save: vi.fn().mockResolvedValue(undefined),
  copy: vi.fn().mockResolvedValue(undefined),
  ...overrides,
});

const openHistory = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(screen.getByRole("button", { name: "Item menu" }));
  (await screen.findByRole("menuitem", { name: "Version history" })).focus();
  await user.keyboard("{ArrowRight}");
  (await screen.findByRole("menuitem", { name: "See all versions" })).focus();
  await user.keyboard("{Enter}");
  return screen.findByRole("dialog");
};

/** The versions listed, newest first: the buttons that choose one, which
 *  open no menu. */
const versionsIn = async (sheet: HTMLElement) => {
  await within(sheet).findAllByRole("button", { name: /Options for the version/ });
  return within(sheet)
    .getAllByRole("button")
    .filter(
      (button) => button.hasAttribute("aria-expanded") && !button.hasAttribute("aria-haspopup")
    );
};

describe("the latest versions, in the item's menu", () => {
  it("are read past a sitting longer than a page", async () => {
    const sitting = (id: number, hours: number) =>
      buildRevision({ id, occurred_at: at(hours), editors: [] });
    server.use(
      communityHttp.get(`/history/file/${FILE}`, ({ request }) =>
        HttpResponse.json(
          new URL(request.url).searchParams.has("cursor")
            ? { items: [sitting(20, 4), sitting(10, 1)], next_cursor: null }
            : { items: [sitting(40, 4.2), sitting(30, 4.1)], next_cursor: 30 }
        )
      )
    );
    const user = userEvent.setup();
    renderWithProviders(<Page save={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Item menu" }));
    (await screen.findByRole("menuitem", { name: "Version history" })).focus();
    await user.keyboard("{ArrowRight}");

    // The sitting, the one before it, and the way to the rest.
    const menu = (await screen.findByRole("menuitem", { name: "See all versions" })).parentElement;
    await waitFor(() =>
      expect(within(menu as HTMLElement).getAllByRole("menuitem")).toHaveLength(3)
    );
  });
});

describe("version history with a body", () => {
  it("draws the version chosen on the page, the current one too, and the live body once none is", async () => {
    serve();
    const user = userEvent.setup();
    renderWithProviders(<Page save={vi.fn()} body={documentBody()} />);

    const sheet = await openHistory(user);
    const [current, second] = await versionsIn(sheet);
    const page = screen.getByTestId("page");
    await user.click(second);
    expect(await within(page).findByText("Drawn: Second draft")).toBeVisible();

    await user.click(second);
    expect(page).toHaveTextContent("The live body");
    // The rename after it changed no words.
    await user.click(current);
    expect(await within(page).findByText("Drawn: Second draft")).toBeVisible();
  });

  it("compares with any earlier version, each change in whoever made it's colour, and sums the changes up", async () => {
    serve();
    const asked: unknown[] = [];
    server.use(
      communityHttp.get("/settings/ai/resolved", () =>
        HttpResponse.json({ enabled: true, source: "platform" })
      ),
      communityHttp.post(`/history/file/${FILE}/ai/summary`, async ({ request }) => {
        asked.push(await request.json());
        return new HttpResponse(
          `${JSON.stringify({ text: "The first draft became the second." })}\n`,
          {
            headers: { "Content-Type": "application/jsonl" },
          }
        );
      })
    );
    const user = userEvent.setup();
    renderWithProviders(<Page save={vi.fn()} body={documentBody()} />);

    const sheet = await openHistory(user);
    const [current] = await versionsIn(sheet);
    await user.click(current);
    const page = screen.getByTestId("page");
    await user.click(await within(page).findByRole("switch", { name: "Show changes" }));
    // Against the version before it, the rename: no words changed.
    expect(
      await within(page).findByText("Nothing in it changed since the version before.")
    ).toBeVisible();

    await user.click(within(page).getByRole("combobox", { name: "Since" }));
    // The oldest is last: the first draft.
    const options = within(await screen.findByRole("listbox")).getAllByRole("option");
    await user.click(options[options.length - 1]);
    expect(await within(page).findByText("Second", { selector: "ins" })).toBeInTheDocument();
    expect(within(page).getByText("First", { selector: "del" })).toBeInTheDocument();

    // AI sums up the changes compared: from the first draft to the version shown.
    await user.click(within(page).getByRole("button", { name: "Summarize changes" }));
    const summary = await screen.findByRole("dialog", { name: "Summary of changes" });
    await user.click(within(summary).getByRole("button", { name: "Summarize changes" }));
    expect(await within(summary).findByText("The first draft became the second.")).toBeVisible();
    expect(asked).toEqual([{ since: 10, until: 20 }]);
  });

  it("shows what changed since the version before, and nothing to compare for the first", async () => {
    serve();
    const user = userEvent.setup();
    renderWithProviders(<Page save={vi.fn()} body={documentBody()} />);

    const sheet = await openHistory(user);
    const [, second] = await versionsIn(sheet);
    await user.click(second);
    const page = screen.getByTestId("page");
    await user.click(await within(page).findByRole("switch", { name: "Show changes" }));
    expect(await within(page).findByText("Second", { selector: "ins" })).toBeInTheDocument();
    expect(within(page).getByText("First", { selector: "del" })).toBeInTheDocument();

    await user.click(second);
    const [, , first] = await versionsIn(sheet);
    await user.click(first);
    expect(await within(page).findByText("Drawn: First draft")).toBeVisible();
    expect(within(page).getByRole("switch", { name: "Show changes" })).toBeDisabled();
  });

  it("puts the fields back, then the body as it was, through the body's own save", async () => {
    serve();
    const save = vi.fn().mockResolvedValue(undefined);
    const body = documentBody();
    const user = userEvent.setup();
    renderWithProviders(<Page save={save} body={body} />);

    const sheet = await openHistory(user);
    await versionsIn(sheet);
    const menus = within(sheet).getAllByRole("button", { name: /Options for the version/ });
    await user.click(menus[2]);
    await user.click(await screen.findByRole("menuitem", { name: "Restore this version" }));
    await user.click(await screen.findByRole("button", { name: "Restore" }));

    await waitFor(() => expect(body.save).toHaveBeenCalledWith(doc("First draft")));
    expect(save).toHaveBeenCalledWith({ name: "Old" });
  });

  it("puts a tag back with its value, and empties one whose value was given since", async () => {
    // At eleven Stage came off, holding Draft, and Notes, on it with no
    // value, was written again holding one.
    const tagRow = (tag_id: number, value_text: string | null) => ({
      entity_type: "file",
      entity_id: FILE,
      tag_id,
      value_text,
    });
    const edit = (id: number, action: string, row: Record<string, unknown>) =>
      buildRevision({
        id,
        occurred_at: at(3),
        editors: [],
        source: "tag_values",
        action,
        changes: null,
        source_row: row,
      });
    serve([
      edit(42, "created", tagRow(5, "Later")),
      edit(41, "deleted", tagRow(5, null)),
      edit(40, "deleted", tagRow(4, "Draft")),
      ...REVISIONS,
    ]);
    const sent: unknown[] = [];
    server.use(
      tagsHandler([
        buildTag({ id: 4, name: "Stage", type: PropertyType.text }),
        buildTag({ id: 5, name: "Notes", type: PropertyType.text }),
      ]),
      communityHttp.put(`/tags/values/file/${FILE}`, async ({ request }) => {
        sent.push(await request.json());
        return HttpResponse.json({ items: [] });
      })
    );
    const notes = buildTagSummary({
      id: 5,
      name: "Notes",
      type: PropertyType.text,
      value: "Later",
    });
    const user = userEvent.setup();
    const file = { id: FILE, tags: [notes] };
    renderWithProviders(<Page save={vi.fn()} item={file} />);

    const sheet = await openHistory(user);
    // Notes, on it throughout, lists its value; Stage, its going.
    const [latest] = await versionsIn(sheet);
    await user.click(latest);
    expect(await within(sheet).findByText("Notes")).toBeVisible();
    expect(within(sheet).queryByText("Nothing here you can see changed.")).toBeNull();
    const menus = within(sheet).getAllByRole("button", { name: /Options for the version/ });
    await user.click(menus[1]);
    await user.click(await screen.findByRole("menuitem", { name: "Restore this version" }));
    await user.click(await screen.findByRole("button", { name: "Restore" }));

    await waitFor(() =>
      expect(sent).toEqual([
        {
          tags: [
            { tag_id: 5, value: null },
            { tag_id: 4, value: "Draft" },
          ],
        },
      ])
    );
  });

  it("makes a copy holding a version's body", async () => {
    serve();
    const body = documentBody();
    const user = userEvent.setup();
    renderWithProviders(<Page save={vi.fn()} body={body} />);

    const sheet = await openHistory(user);
    await versionsIn(sheet);
    const menus = within(sheet).getAllByRole("button", { name: /Options for the version/ });
    await user.click(menus[1]);
    await user.click(await screen.findByRole("menuitem", { name: "Make a copy" }));

    await waitFor(() => expect(body.copy).toHaveBeenCalledWith(doc("Second draft")));
  });
});

describe("changes since the reader last opened it", () => {
  it("offers what others changed in the body since, and marks their versions new", async () => {
    serve();
    const user = userEvent.setup();
    const reader = buildUser({ id: 42 });
    // Between the first save and the second.
    await setItem(
      activityLastVisitKey(reader.id, 1, `file:${FILE}`),
      new Date(Date.UTC(2026, 10, 1, 8, 30)).toISOString()
    );
    renderWithProviders(<Page save={vi.fn()} body={documentBody()} />, { auth: { user: reader } });

    await user.click(await screen.findByRole("button", { name: "See changes" }));
    const page = screen.getByTestId("page");
    expect(await within(page).findByText("Second", { selector: "ins" })).toBeInTheDocument();
    expect(within(page).getByText("First", { selector: "del" })).toBeInTheDocument();
    // The rename and the second save came after; the first save did not.
    const rows = await versionsIn(await screen.findByRole("dialog"));
    expect(rows.map((row) => within(row).queryByText("New") !== null)).toEqual([true, true, false]);
  });

  it("offers nothing where only the reader changed it since", async () => {
    const reader = buildUser({ id: 42 });
    serve(REVISIONS.map((revision) => ({ ...revision, editors: [reader.id] })));
    await setItem(
      activityLastVisitKey(reader.id, 1, `file:${FILE}`),
      new Date(Date.UTC(2026, 10, 1, 8, 30)).toISOString()
    );
    renderWithProviders(<Page save={vi.fn()} body={documentBody()} />, { auth: { user: reader } });

    await screen.findByRole("button", { name: "Item menu" });
    await waitFor(() => expect(screen.queryByRole("button", { name: "See changes" })).toBeNull());
  });
});

describe("version history of an uploaded file", () => {
  // Version 1 was uploaded before the file had a history: no revision names it.
  const UPLOADS: RevisionRead[] = [
    buildRevision({
      id: 31,
      occurred_at: at(2),
      editors: [],
      source: "files",
      changes: { current_version_id: [40, 41] },
    }),
    buildRevision({
      id: 30,
      occurred_at: at(2),
      editors: [],
      source: "file_versions",
      action: "created",
      changes: null,
      source_row: { id: 41, file_id: FILE, version_number: 2, original_filename: "b.pdf" },
    }),
  ];
  const kept = [
    {
      id: 41,
      version_number: 2,
      is_current: true,
      created_at: at(2),
      original_filename: "b.pdf",
    },
    {
      id: 40,
      version_number: 1,
      is_current: false,
      created_at: at(0),
      original_filename: "a.pdf",
    },
  ];

  it("lists every upload the file keeps: shown, put back and deleted from there", async () => {
    serve(UPLOADS);
    server.use(
      communityHttp.get(`/files/${FILE}/versions`, () => HttpResponse.json({ items: kept }))
    );
    const save = vi.fn().mockResolvedValue(undefined);
    const user = userEvent.setup();
    renderWithProviders(<Page save={save} uploads={{ canDelete: true }} />);

    const sheet = await openHistory(user);
    expect(within(sheet).getByRole("button", { name: "Upload new version" })).toBeVisible();
    const uploads = await within(sheet).findByRole("list", { name: "Uploaded versions" });
    const older = await within(uploads).findByRole("button", { name: /Version 1/ });

    await user.click(older);
    expect(screen.getByTestId("upload")).toHaveTextContent("40");
    await user.click(older);
    expect(screen.getByTestId("upload")).toHaveTextContent("current upload");

    await user.click(within(uploads).getByRole("button", { name: "Options for version 1" }));
    expect(await screen.findByRole("menuitem", { name: "Delete version 1" })).toBeVisible();
    await user.click(screen.getByRole("menuitem", { name: "Restore this version" }));
    await user.click(await screen.findByRole("button", { name: "Restore" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ current_version_id: 40 }));
  });

  it("offers deleting to nobody else, and putting back only an older upload", async () => {
    serve(UPLOADS);
    server.use(
      communityHttp.get(`/files/${FILE}/versions`, () => HttpResponse.json({ items: kept }))
    );
    const user = userEvent.setup();
    renderWithProviders(<Page save={vi.fn()} uploads={{ canDelete: false }} />);

    const sheet = await openHistory(user);
    const uploads = await within(sheet).findByRole("list", { name: "Uploaded versions" });
    await within(uploads).findByRole("button", { name: /Version 1/ });
    expect(
      within(uploads).queryByRole("button", { name: "Options for version 2" })
    ).not.toBeInTheDocument();
    await user.click(within(uploads).getByRole("button", { name: "Options for version 1" }));
    expect(await screen.findByRole("menuitem", { name: "Restore this version" })).toBeVisible();
    expect(screen.queryByRole("menuitem", { name: /Delete version/ })).not.toBeInTheDocument();
  });
});
