/**
 * The shelf every card-grid tool is browsed from, asked once for all of them.
 *
 * Each tool used to carry its own copy of this page, so each would have needed
 * its own copy of these tests. The cases come from the page's own `TOOL_INDEX`:
 * add a tool with an entry and it is covered here the moment it exists.
 *
 * What only one tool's list takes — a file's type — is asked of that tool
 * alone, at the bottom. So is what only one tool configures today (files
 * dropped on the list, the reader's own order): the page does it for any tool
 * whose entry asks, and files and projects are the ones that do.
 */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it, onTestFinished } from "vitest";

import {
  buildContact,
  buildFolder,
  buildNotificationPlace,
  buildProject,
  buildToolPlugin,
  buildToolRowRead,
  ownerCan,
  readerCan,
  shelfDefinition,
  TOOL_PLUGIN_UID,
} from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import i18n from "@/__tests__/helpers/i18n-test";
import { server } from "@/__tests__/helpers/msw-server";
import { createTestQueryClient, renderPage } from "@/__tests__/helpers/render";
import { keepViewPreferences } from "@/__tests__/helpers/viewPreferences";
import { Tool } from "@/api/generated/initiativeAPI.schemas";
import { VIEW_PREFERENCES_QUERY_KEY } from "@/hooks/useViewPreference";
import { queryClient } from "@/lib/queryClient";
import { setItem } from "@/lib/storage";
import { TOOLS, toolCamelPlural, toolListingKind, toolRouteSegment, toolViews } from "@/lib/tools";
import { viewPreferencesQueryKey } from "@/lib/viewPreferences";
import type { TranslateFn } from "@/types/i18n";

import { type ToolIndexEntry, ToolIndexPage, toolIndexEntry } from "./ToolIndexPage";
import { toolTableStorageKey } from "./ToolIndexTable";

const INITIATIVE_ID = 1;

/** Every tool this page serves, each with what it calls its own strings. */
const CASES = TOOLS.flatMap((tool) => {
  const entry = toolIndexEntry(tool);
  return entry ? [{ tool, entry }] : [];
});

/** The keys come from the table, so the loose signature the page itself uses. */
const translate = i18n.t.bind(i18n) as TranslateFn;

/** One of the tool's own strings, read through the key the table declares. */
const copy = (tool: Tool, key: keyof ToolIndexEntry["text"]) =>
  translate(toolIndexEntry(tool)?.text[key] ?? "", { ns: toolCamelPlural(tool) });

/** A string from the shared toolbar/panel chrome. */
const shared = (key: string) => translate(key, { ns: "common" });

/**
 * Fields a tool's card reads beyond the ones every row has. Written out rather
 * than generated: a card that starts reading a new field should fail here
 * loudly rather than render a blank.
 */
const CARD_FIELDS: Partial<Record<Tool, Record<string, unknown>>> = {
  file: {
    file_type: "lexical",
    kind: "document",
    file_url: null,
    featured_image_url: null,
    is_template: false,
    properties: [],
    file_content_type: null,
    original_filename: null,
    smart_link_url: null,
  },
  project: {
    icon: null,
    is_template: false,
    pinned_at: null,
    task_summary: { total: 0, completed: 0 },
  },
};

const row = (
  tool: Tool,
  fields: { id: number; name: string; archived_at?: string | null; folder_id?: number | null }
) =>
  tool === Tool.contact
    ? buildContact({ initiative_id: INITIATIVE_ID, ...fields })
    : {
        description: null,
        initiative_id: INITIATIVE_ID,
        community_id: 1,
        created_by: 1,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
        archived_at: null,
        can: ownerCan(),
        comments_enabled: false,
        comment_count: 0,
        tags: [],
        grants: [],
        ...CARD_FIELDS[tool],
        ...fields,
      };

/**
 * Serve the tool's list endpoint, honouring what every tool's page can ask
 * for: which archive state, a search, and a page. Every request is kept, so a
 * test can read what the page sent.
 */
const stubList = (tool: Tool, rows: { name: string; archived_at?: string | null }[]) => {
  const requests: URLSearchParams[] = [];
  server.use(
    communityHttp.get(`/${toolRouteSegment(tool)}`, ({ request }) => {
      const params = new URL(request.url).searchParams;
      requests.push(params);
      const wantArchived = params.get("archived") === "true";
      const search = (params.get("search") ?? "").toLowerCase();
      const matching = rows.filter(
        (item) =>
          Boolean(item.archived_at) === wantArchived &&
          (!search || item.name.toLowerCase().includes(search))
      );
      const page = Number(params.get("page") ?? 1);
      const pageSize = Number(params.get("page_size") ?? 20);
      return HttpResponse.json({
        items: matching.slice((page - 1) * pageSize, page * pageSize),
        total_count: matching.length,
        page,
        page_size: pageSize,
        has_next: page * pageSize < matching.length,
      });
    })
  );
  return requests;
};

const renderIndex = (tool: Tool, routerSearch?: Record<string, unknown>) =>
  renderPage(() => <ToolIndexPage tool={tool} fixedInitiativeId={INITIATIVE_ID} canCreate />, {
    routerSearch,
  });

describe("the tool index page", () => {
  it.each(CASES)(
    "$tool names its own empty shelf, its marketplace shelf and its filters",
    async ({ tool }) => {
      stubList(tool, []);

      renderIndex(tool);

      expect(await screen.findByText(copy(tool, "emptyTitle"))).toBeInTheDocument();
      expect(screen.getByText(copy(tool, "emptyBody"))).toBeInTheDocument();
      // The tool's own shelf in the marketplace, where the marketplace has one.
      const kind = toolListingKind(tool);
      const browse = screen.queryByRole("link", { name: "Browse the marketplace" });
      if (kind) expect(browse).toHaveAttribute("href", `/c/1/marketplace?kind=${kind}`);
      else expect(browse).not.toBeInTheDocument();

      const button = screen.getByRole("button", { name: shared("toolbar.filters") });
      expect(button).toHaveAttribute("aria-expanded", "false");
      await userEvent.click(button);
      expect(button).toHaveAttribute("aria-expanded", "true");
    }
  );

  it.each(CASES)("$tool reaches its archived rows from the toolbar", async ({ tool }) => {
    const requests = stubList(tool, [
      row(tool, { id: 1, name: "Still in use" }),
      row(tool, { id: 2, name: "Put away", archived_at: "2026-02-01T00:00:00Z" }),
    ]);
    server.use(
      communityHttp.get(`/tools/${tool}/counts`, ({ request }) => {
        expect(new URL(request.url).searchParams.get("initiative_id")).toBe(`${INITIATIVE_ID}`);
        return HttpResponse.json({
          views: { active: 1, archived: 1 },
          tag_counts: {},
          untagged_count: 0,
        });
      })
    );

    renderIndex(tool);

    expect(await screen.findByText("Still in use")).toBeInTheDocument();
    expect(screen.queryByText("Put away")).not.toBeInTheDocument();

    const archived = screen.getByRole("radio", { name: shared("toolViewFilter.archived") });
    await waitFor(() => expect(archived).toHaveTextContent("1"));
    await userEvent.click(archived);

    expect(await screen.findByText("Put away")).toBeInTheDocument();
    await waitFor(() => expect(requests.at(-1)?.get("archived")).toBe("true"));
    // Nothing is made into the archive.
    expect(screen.queryByRole("button", { name: copy(tool, "create") })).not.toBeInTheDocument();
  });

  it.each(CASES)(
    "$tool searches on the server, and says so when nothing matches",
    async ({ tool }) => {
      const requests = stubList(tool, [row(tool, { id: 1, name: "Findable" })]);

      renderIndex(tool);
      expect(await screen.findByText("Findable")).toBeInTheDocument();

      await userEvent.type(
        screen.getByLabelText(translate("filters.searchLabel", { ns: toolCamelPlural(tool) })),
        "nothing here"
      );

      // Not the empty shelf: the tool has rows, they are just not these.
      expect(await screen.findByText(copy(tool, "noMatches"))).toBeInTheDocument();
      expect(screen.queryByText(copy(tool, "emptyTitle"))).not.toBeInTheDocument();
      // Sent once, after the typing stopped, rather than once a keystroke.
      expect(requests.map((params) => params.get("search")).filter(Boolean)).toEqual([
        "nothing here",
      ]);
    }
  );

  it.each(CASES)("$tool opens its own folders, and makes one in them", async ({ tool }) => {
    const requests = stubList(tool, [row(tool, { id: 1, name: "Kept" })]);
    const plans = buildFolder({ tool, name: "Plans" });
    server.use(
      communityHttp.get("/folders", ({ request }) => {
        expect(new URL(request.url).searchParams.get("tool")).toBe(tool);
        return HttpResponse.json({ items: [plans] });
      })
    );

    renderIndex(tool);
    await userEvent.click((await screen.findAllByRole("button", { name: /^Plans/ }))[0]);
    await waitFor(() => expect(requests.at(-1)?.get("folder_id")).toBe(String(plans.id)));

    await userEvent.click(await screen.findByRole("button", { name: copy(tool, "create") }));
    expect(within(await screen.findByRole("dialog")).getByText("Plans")).toBeInTheDocument();
  });

  it.each(CASES)("$tool shows the folders a row is in under its name", async ({ tool }) => {
    const trip = buildFolder({ tool, name: "Trip" });
    const day = buildFolder({ tool, name: "Day 1", parent_id: trip.id });
    stubList(tool, [
      row(tool, { id: 1, name: "Filed", folder_id: day.id }),
      row(tool, { id: 2, name: "Loose", folder_id: null }),
    ]);
    server.use(communityHttp.get("/folders", () => HttpResponse.json({ items: [trip, day] })));

    // On its card, and in the table, whichever folder the list is open on;
    // nothing for the row in none.
    for (const layout of ["grid", "list"]) {
      const queryClient = createTestQueryClient();
      queryClient.setQueryData(VIEW_PREFERENCES_QUERY_KEY, {
        items: { [`${tool}:view-mode`]: layout },
      });
      const page = renderPage(
        () => <ToolIndexPage tool={tool} fixedInitiativeId={INITIATIVE_ID} canCreate />,
        { queryClient }
      );
      await screen.findByText("Loose");
      expect(await screen.findAllByText("Trip / Day 1")).toHaveLength(1);
      page.unmount();
    }
  });

  it.each(CASES.filter(({ entry }) => !entry.CreateDialog))(
    "$tool is created from the shared dialog",
    async ({ tool }) => {
      stubList(tool, []);
      let sent: unknown;
      server.use(
        communityHttp.post(`/${toolRouteSegment(tool)}`, async ({ request }) => {
          sent = await request.json();
          return HttpResponse.json(row(tool, { id: 9, name: "Fresh" }));
        })
      );

      renderIndex(tool);
      await userEvent.click(await screen.findByRole("button", { name: copy(tool, "create") }));

      const dialog = await screen.findByRole("dialog");
      expect(within(dialog).getByText(copy(tool, "createDescription"))).toBeInTheDocument();
      // A ready-made one from the tool's shelf, where the marketplace has one.
      const kind = toolListingKind(tool);
      const browse = within(dialog).queryByRole("link", { name: "Browse the marketplace" });
      if (kind) expect(browse).toHaveAttribute("href", `/c/1/marketplace?kind=${kind}`);
      else expect(browse).not.toBeInTheDocument();
      await userEvent.type(
        within(dialog).getByLabelText(translate("name", { ns: toolCamelPlural(tool) })),
        "Fresh"
      );
      await userEvent.click(within(dialog).getByRole("button", { name: copy(tool, "create") }));

      await waitFor(() =>
        expect(sent).toMatchObject({ name: "Fresh", initiative_id: INITIATIVE_ID })
      );
    }
  );

  it.each(CASES)(
    "$tool asks for its list a page at a time, each row at its own address",
    async ({ tool }) => {
      const requests = stubList(tool, [row(tool, { id: 7, name: "Paged" })]);

      renderIndex(tool);

      const link = (await screen.findByText("Paged")).closest("a");
      expect(link).toHaveAttribute("href", `/c/1/i/${INITIATIVE_ID}/${toolRouteSegment(tool)}/7`);
      expect(requests.at(-1)?.get("page")).toBe("1");
      expect(requests.at(-1)?.get("page_size")).toBe("20");
      expect(
        screen.getByText(translate("pagination.rangeOf", { ns: "ui", start: 1, end: 1, total: 1 }))
      ).toBeInTheDocument();
    }
  );

  it.each(CASES)("$tool leaves a page past its end for its last one", async ({ tool }) => {
    const requests = stubList(tool, [row(tool, { id: 1, name: "Survivor" })]);

    // A link to page 3 of a list that now holds one row.
    renderIndex(tool, { page: 3 });

    expect(await screen.findByText("Survivor")).toBeInTheDocument();
    expect(requests.map((params) => params.get("page"))).toEqual(["3", "1"]);
  });

  it.each(CASES)("$tool marks the row with something unread", async ({ tool }) => {
    stubList(tool, [
      row(tool, { id: 7, name: "Talked about" }),
      row(tool, { id: 8, name: "Quiet" }),
    ]);
    server.use(
      http.get("/api/v1/notifications/unread", () =>
        HttpResponse.json({ places: [buildNotificationPlace({ tool, resource_id: 7 })] })
      )
    );

    renderIndex(tool);

    await screen.findByText("Quiet");
    const dot = await screen.findByRole("img", { name: translate("communities:unreadHere") });
    expect(screen.getAllByRole("img", { name: translate("communities:unreadHere") })).toHaveLength(
      1
    );
    expect(dot.parentElement).toHaveTextContent("Talked about");
  });
});

describe("the tool index page's value filter", () => {
  it("offers only the tags of the initiative the list is in", async () => {
    stubList(Tool.wiki, [row(Tool.wiki, { id: 1, name: "Running" })]);
    const asked: URLSearchParams[] = [];
    server.use(
      communityHttp.get("/tags", ({ request }) => {
        asked.push(new URL(request.url).searchParams);
        return HttpResponse.json({ items: [] });
      })
    );

    renderIndex(Tool.wiki);
    await screen.findByText("Running");
    await userEvent.click(screen.getByRole("button", { name: shared("toolbar.filters") }));

    const initiatives = () => asked.map((params) => params.get("initiative_id"));
    await waitFor(() => expect(initiatives()).toContain(String(INITIATIVE_ID)));
    // The community's alone, or with this initiative's: never another's.
    expect(initiatives().filter((id) => id !== null && id !== String(INITIATIVE_ID))).toEqual([]);
  });
});

describe("the tool index page's templates", () => {
  it.each(CASES.filter(({ tool }) => toolViews(tool).includes("templates")))(
    "$tool keeps its templates in a view of their own, with nothing to create there",
    async ({ tool }) => {
      const requests = stubList(tool, []);

      renderIndex(tool);
      await screen.findByText(copy(tool, "emptyTitle"));
      expect(requests.at(-1)?.get("is_template")).toBe("false");

      await userEvent.click(
        screen.getByRole("radio", { name: shared("toolViewFilter.templates") })
      );

      await waitFor(() => expect(requests.at(-1)?.get("is_template")).toBe("true"));
      expect(await screen.findByText(shared("toolIndex.emptyTemplatesTitle"))).toBeInTheDocument();
      expect(
        screen.queryByRole("button", {
          name: translate("createFirst", { ns: toolCamelPlural(tool) }),
        })
      ).not.toBeInTheDocument();
    }
  );
});

describe("the tool index page's bulk actions", () => {
  const select = async (name: string) => {
    await userEvent.click(screen.getByRole("button", { name: shared("toolbar.moreActions") }));
    await userEvent.click(
      await screen.findByRole("menuitem", { name: shared("toolbar.selectItems") })
    );
    await userEvent.click(await screen.findByRole("button", { name, pressed: false }));
  };

  it("duplicates through the tool's own route and deletes a selection in one request", async () => {
    stubList(Tool.wiki, [
      row(Tool.wiki, { id: 4, name: "Standup" }),
      row(Tool.wiki, { id: 5, name: "Retro" }),
      row(Tool.wiki, { id: 6, name: "Review" }),
    ]);
    const duplicated: string[] = [];
    const deletions: { kind: string; ids: number[] }[] = [];
    server.use(
      communityHttp.post("/wikis/:id/duplicate", ({ params }) => {
        duplicated.push(String(params.id));
        return HttpResponse.json({ id: 40, initiative_id: INITIATIVE_ID });
      }),
      communityHttp.post("/delete/:kind/bulk", async ({ params, request }) => {
        const { entity_ids } = (await request.json()) as { entity_ids: number[] };
        deletions.push({ kind: String(params.kind), ids: [...entity_ids].sort() });
        return HttpResponse.json({ updated_count: entity_ids.length });
      })
    );

    renderIndex(Tool.wiki);
    await screen.findByText("Standup");

    await select("Standup");
    await userEvent.click(screen.getByRole("button", { name: shared("bulkActions.duplicate") }));
    await waitFor(() => expect(duplicated).toEqual(["4"]));

    // Shift extends from the card last picked, from the keyboard as from a click.
    await select("Standup");
    screen.getByRole("button", { name: "Review", pressed: false }).focus();
    await userEvent.keyboard("{Shift>}{Enter}{/Shift}");
    expect(screen.getByRole("button", { name: "Retro", pressed: true })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: shared("delete") }));
    const confirm = await screen.findByRole("alertdialog");
    await userEvent.click(within(confirm).getByRole("button", { name: shared("delete") }));
    await waitFor(() => expect(deletions).toEqual([{ kind: "wiki", ids: [4, 5, 6] }]));
  });

  it("acts on every picked card from a right click on one, and on a card alone otherwise", async () => {
    stubList(Tool.wiki, [
      row(Tool.wiki, { id: 4, name: "Standup" }),
      row(Tool.wiki, { id: 5, name: "Retro" }),
      row(Tool.wiki, { id: 6, name: "Review" }),
    ]);
    const deletions: number[][] = [];
    server.use(
      communityHttp.post("/delete/:kind/bulk", async ({ request }) => {
        const { entity_ids } = (await request.json()) as { entity_ids: number[] };
        deletions.push([...entity_ids].sort());
        return HttpResponse.json({ updated_count: entity_ids.length });
      })
    );

    renderIndex(Tool.wiki);
    await screen.findByText("Standup");
    await select("Standup");
    await userEvent.click(screen.getByRole("button", { name: "Retro", pressed: false }));

    // Not picked: that card's own menu, and the picked set stays as it was.
    fireEvent.contextMenu(screen.getByRole("button", { name: "Review", pressed: false }));
    expect(
      await screen.findByRole("menuitem", { name: shared("itemMenu.open") })
    ).toBeInTheDocument();
    // A wiki opens on its first page, which shows that page's history.
    expect(
      screen.queryByRole("menuitem", { name: translate("history:open") })
    ).not.toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(screen.getByRole("button", { name: "Standup", pressed: true })).toBeInTheDocument();

    // Picked: the selection bar's actions, Delete last.
    fireEvent.contextMenu(screen.getByRole("button", { name: "Retro", pressed: true }));
    const menu = await screen.findByRole("menu");
    expect(
      within(menu)
        .getAllByRole("menuitem")
        .map((item) => item.textContent)
    ).toEqual([
      translate("exports:export.button"),
      shared("bulkActions.editTags"),
      shared("bulkActions.duplicate"),
      translate("access:bulkBar.editAccess"),
      shared("delete"),
    ]);
    await userEvent.click(within(menu).getByRole("menuitem", { name: shared("delete") }));
    const confirm = await screen.findByRole("alertdialog");
    await userEvent.click(within(confirm).getByRole("button", { name: shared("delete") }));
    await waitFor(() => expect(deletions).toEqual([[4, 5]]));
  });

  it("refuses sharing on an archived selection, and says why", async () => {
    stubList(Tool.project, [
      buildProject({
        name: "Planescape Detour",
        // What an archived project arrives as: nothing on it may be changed
        // but taking it back out.
        can: { ...readerCan({ unarchive: true }), configure: false },
        archived_at: "2026-06-01T00:00:00.000Z",
      }),
    ]);

    renderIndex(Tool.project, { status: "archived" });
    await screen.findByText("Planescape Detour");
    await select("Planescape Detour");

    const editAccess = screen.getByRole("button", { name: translate("access:bulkBar.editAccess") });
    expect(editAccess).toBeDisabled();
    expect(editAccess).toHaveAttribute("title", translate("access:bulkBar.archived"));
  });

  it("copies templates it can only read, and refreshes the list when part of a batch fails", async () => {
    const readOnly = { ...ownerCan(), edit: false, delete: false };
    const templates = [
      {
        ...row(Tool.file, { id: 6, name: "Brief template" }),
        is_template: true,
        can: readOnly,
      },
      { ...row(Tool.file, { id: 7, name: "Memo template" }), is_template: true, can: readOnly },
    ];
    const requests = stubList(Tool.file, templates);
    server.use(
      communityHttp.post("/files/:id/duplicate", ({ params }) =>
        params.id === "6"
          ? HttpResponse.json({ id: 60, initiative_id: INITIATIVE_ID })
          : new HttpResponse(null, { status: 500 })
      )
    );

    // The app's own client, which the bulk action's refresh reaches.
    renderPage(
      () => <ToolIndexPage tool={Tool.file} fixedInitiativeId={INITIATIVE_ID} canCreate />,
      { routerSearch: { status: "templates" }, queryClient }
    );
    onTestFinished(() => queryClient.clear());
    await screen.findByText("Brief template");
    await select("Brief template");
    await userEvent.click(
      await screen.findByRole("button", { name: "Memo template", pressed: false })
    );

    const listed = requests.length;
    const duplicate = screen.getByRole("button", { name: shared("bulkActions.duplicate") });
    expect(duplicate).toBeEnabled();
    await userEvent.click(duplicate);
    // The copy that landed is real: the list is read again despite the failure.
    await waitFor(() => expect(requests.length).toBeGreaterThan(listed));
  });
});

describe("a tool plug-in's index page", () => {
  const shelf = `shelf.${TOOL_PLUGIN_UID.toLowerCase()}`;

  it("lists its rows as every tool's cards, newest first, in every tool's views", async () => {
    const requests: URLSearchParams[] = [];
    server.use(
      communityHttp.get("/plugins", () =>
        HttpResponse.json({ items: [buildToolPlugin({ definition: shelfDefinition() })] })
      ),
      communityHttp.get(`/plugin-tools/${shelf}`, ({ request }) => {
        requests.push(new URL(request.url).searchParams);
        return HttpResponse.json({
          items: [
            buildToolRowRead({
              kind: shelf,
              id: 5,
              initiative_id: INITIATIVE_ID,
              name: "Novels",
              fields: { about: "Long ones" },
            }),
          ],
          total_count: 1,
          page: 1,
          page_size: 0,
          has_next: false,
          has_prev: false,
        });
      }),
      communityHttp.get(`/tools/${shelf}/counts`, () =>
        HttpResponse.json({ views: { active: 1, archived: 2 }, tag_counts: {}, untagged_count: 0 })
      )
    );

    renderPage(() => <ToolIndexPage tool={shelf} fixedInitiativeId={INITIATIVE_ID} canCreate />);

    // The card a built-in tool's row has: its name the heading, the text field
    // its declared card places the description, the whole card its page.
    const card = await screen.findByRole("link", { name: /Novels/ });
    expect(card).toHaveAttribute("href", `/c/1/i/${INITIATIVE_ID}/t/${shelf}/5`);
    expect(within(card).getByRole("heading", { name: "Novels", level: 3 })).toBeInTheDocument();
    expect(within(card).getByText("Long ones")).toBeInTheDocument();
    expect(within(card).queryByText("About")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create Shelf" })).toBeInTheDocument();
    expect(requests[0]?.get("sort")).toBe("-updated_at");
    // The archive counted, as every tool's is.
    await waitFor(() =>
      expect(
        screen.getByRole("radio", { name: shared("toolViewFilter.archived") })
      ).toHaveTextContent("2")
    );

    // Its list view is the table it declares, its tags every tool's.
    await userEvent.click(screen.getByRole("button", { name: shared("toolbar.view") }));
    await userEvent.click(
      await screen.findByRole("menuitemradio", { name: shared("toolbar.viewList") })
    );
    expect(await screen.findByRole("columnheader", { name: /About/ })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: shared("toolbar.view") }));
    expect(
      await screen.findByRole("menuitemcheckbox", { name: shared("toolbar.viewTags") })
    ).toBeInTheDocument();
  });
});

describe("the file index page", () => {
  const files = (key: string) => translate(key, { ns: "files" });

  /** Rendered in the layout a reader left every files list in, as an older
   *  release kept it on the account, with what community 1 keeps. */
  const renderIn = (
    layout: "grid" | "list" | "tags",
    canCreate = true,
    kept: Record<string, unknown> = {}
  ) => {
    const queryClient = createTestQueryClient();
    queryClient.setQueryData(VIEW_PREFERENCES_QUERY_KEY, {
      items: { [`${Tool.file}:view-mode`]: layout },
    });
    queryClient.setQueryData(viewPreferencesQueryKey(1), { items: { ...kept } });
    return renderPage(
      () => (
        <ToolIndexPage tool={Tool.file} fixedInitiativeId={INITIATIVE_ID} canCreate={canCreate} />
      ),
      { queryClient }
    );
  };

  it("narrows by type within the view being shown", async () => {
    const requests = stubList(Tool.file, []);

    renderIndex(Tool.file);
    await screen.findByText(copy(Tool.file, "emptyTitle"));
    expect(requests.at(-1)?.get("kind")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: shared("toolbar.filters") }));
    await userEvent.click(screen.getByRole("combobox", { name: files("filters.type") }));
    await userEvent.click(
      await screen.findByRole("option", { name: files("filters.kinds.whiteboard") })
    );

    await waitFor(() => expect(requests.at(-1)?.get("kind")).toBe("whiteboard"));
    expect(requests.at(-1)?.get("is_template")).toBe("false");

    // It is made from a dialog of its own.
    await userEvent.click(await screen.findByRole("button", { name: copy(Tool.file, "create") }));

    const dialog = await screen.findByRole("dialog");
    expect(
      within(dialog).getByRole("tab", { name: files("create.tabUpload") })
    ).toBeInTheDocument();
  });

  it("opens its table in the reader's own order, and remembers another for the next visit", async () => {
    const requests = stubList(Tool.file, [row(Tool.file, { id: 1, name: "Brief" })]);
    const kept = keepViewPreferences(1);

    // No sort asked for: the server lists the files in the order the reader
    // dragged them into, newest first until they do, as projects are.
    const first = renderIn("list");
    await screen.findByText("Brief");
    expect(requests.at(-1)?.get("sort")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: shared("name") }));
    await waitFor(() => expect(requests.at(-1)?.get("sort")).toBe("name"));

    // It is kept for the reader, on any device.
    first.unmount();
    await waitFor(() => expect(Object.keys(kept)).toHaveLength(1));
    requests.length = 0;
    renderIn("list", true, kept);
    await waitFor(() => expect(requests.length).toBeGreaterThan(0));
    expect(requests.at(-1)?.get("sort")).toBe("name");
  });

  it("shows the tag tree beside the layout picked, and keeps it for the next visit", async () => {
    stubList(Tool.file, [row(Tool.file, { id: 1, name: "Brief" })]);
    const kept = keepViewPreferences(1);
    const notTagged = translate("tree.notTagged", { ns: "tags" });

    renderIn("list", true, kept);
    await screen.findByText("Brief");
    expect(screen.queryByText(notTagged)).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: shared("toolbar.view") }));
    await userEvent.click(
      await screen.findByRole("menuitemcheckbox", { name: shared("toolbar.viewTags") })
    );
    // The table stays, with the tree beside it.
    expect((await screen.findAllByText(notTagged)).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: shared("name") })).toBeInTheDocument();
    await waitFor(() =>
      expect(Object.values(kept)).toContainEqual(
        expect.objectContaining({ layout: "list", tags: true })
      )
    );
  });

  it("opens a folder, and hides the folders until asked again", async () => {
    const requests = stubList(Tool.file, [row(Tool.file, { id: 1, name: "Brief" })]);
    const kept = keepViewPreferences(1);
    const plans = buildFolder({ name: "Plans" });
    server.use(
      communityHttp.get("/folders", () =>
        HttpResponse.json({ items: [plans, buildFolder({ name: "2026", parent_id: plans.id })] })
      )
    );

    renderIn("list", true, kept);
    const tree = await screen.findAllByRole("button", { name: /^Plans/ });
    await userEvent.click(tree[0]);
    await waitFor(() => expect(requests.at(-1)?.get("folder_id")).toBe(String(plans.id)));

    await userEvent.click(screen.getByRole("button", { name: shared("toolbar.view") }));
    await userEvent.click(
      await screen.findByRole("menuitemcheckbox", { name: shared("toolbar.viewFolders") })
    );
    await waitFor(() => expect(screen.queryByText("Plans")).not.toBeInTheDocument());
    expect(requests.at(-1)?.get("folder_id")).toBeNull();
    await waitFor(() =>
      expect(Object.values(kept)).toContainEqual(expect.objectContaining({ folders: false }))
    );
  });

  it("opens a folder's menu from a right click on it, in the tree and on a phone", async () => {
    stubList(Tool.file, [row(Tool.file, { id: 1, name: "Brief" })]);
    server.use(
      communityHttp.get("/folders", () =>
        HttpResponse.json({ items: [buildFolder({ name: "Plans" })] })
      )
    );

    renderIn("list", true, keepViewPreferences(1));
    const folders = await screen.findAllByRole("button", { name: /^Plans/ });
    expect(folders).toHaveLength(2);
    for (const plans of folders) {
      fireEvent.contextMenu(plans);
      const items = await screen.findAllByRole("menuitem");
      expect(items.map((item) => item.textContent)).toEqual(
        ["folders.newInside", "folders.rename", "folders.move", "folders.trash"].map((key) =>
          translate(key, { ns: "files" })
        )
      );
      await userEvent.keyboard("{Escape}");
      await waitFor(() => expect(screen.queryByRole("menuitem")).not.toBeInTheDocument());
    }
  });

  describe("file drop", () => {
    const brief = () => new File(["%PDF"], "site-brief.pdf", { type: "application/pdf" });
    const drag = (files: File[]) => ({ dataTransfer: { types: ["Files"], files } });

    it.each(["tags", "grid", "list"] as const)(
      "opens an upload holding a file dropped on the %s layout",
      async (layout) => {
        stubList(Tool.file, [row(Tool.file, { id: 1, name: "Existing" })]);

        const { container } = renderIn(layout);
        await screen.findByText("Existing");
        const root = container.querySelector(".relative.space-y-6") as HTMLElement;
        fireEvent.dragEnter(root, drag([]));
        expect(screen.getByText(files("dropToUpload"))).toBeInTheDocument();
        fireEvent.drop(root, drag([brief()]));

        const dialog = await screen.findByRole("dialog");
        expect(
          within(dialog).getByRole("tab", { name: files("create.tabUpload") })
        ).toHaveAttribute("aria-selected", "true");
        expect(within(dialog).getByText("site-brief.pdf")).toBeInTheDocument();
        expect(within(dialog).getByLabelText(files("create.titleLabel"))).toHaveValue("site-brief");
      }
    );

    it("takes no drop from somebody who may not create files", async () => {
      stubList(Tool.file, [row(Tool.file, { id: 1, name: "Existing" })]);

      const { container } = renderIn("list", false);
      await screen.findByText("Existing");
      const root = container.querySelector(".relative.space-y-6") as HTMLElement;
      fireEvent.dragEnter(root, drag([]));
      expect(screen.queryByText(files("dropToUpload"))).not.toBeInTheDocument();
      fireEvent.drop(root, drag([brief()]));
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
  });
});

describe("the project index page", () => {
  const handles = () =>
    screen.queryAllByRole("button", { name: translate("projects:preview.reorder") });

  it("lists in the reader's own order, and offers the live cards to drag", async () => {
    const requests = stubList(Tool.project, [
      buildProject({ name: "Barovia Arc" }),
      buildProject({ name: "Planescape Detour", archived_at: "2026-06-01T00:00:00.000Z" }),
    ]);

    renderIndex(Tool.project);
    await screen.findByText("Barovia Arc");

    // Asked for no order, the server lists in the reader's own.
    expect(requests.at(-1)?.has("sort")).toBe(false);
    expect(handles()).toHaveLength(1);

    // A search narrows the list, and a cleared one still does until the full
    // list is back: a drop would send only the narrowed rows.
    const search = screen.getByLabelText(translate("projects:filters.searchLabel"));
    await userEvent.type(search, "Barovia");
    await waitFor(() => expect(requests.at(-1)?.get("search")).toBe("Barovia"));
    expect(handles()).toHaveLength(0);
    await userEvent.clear(search);
    expect(handles()).toHaveLength(0);
    await waitFor(() => expect(handles()).toHaveLength(1));

    await userEvent.click(screen.getByRole("radio", { name: shared("toolViewFilter.archived") }));
    expect(await screen.findByText("Planescape Detour")).toBeInTheDocument();
    expect(handles()).toHaveLength(0);
  });

  it("starts a project from the template picked, with the template's description", async () => {
    stubList(Tool.project, [
      buildProject({ id: 4, name: "Sprint", description: "Two weeks of work", is_template: true }),
    ]);
    let sent: unknown;
    server.use(
      communityHttp.post("/projects", async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json(buildProject({ id: 9, name: "Fresh" }));
      })
    );

    renderIndex(Tool.project);
    await userEvent.click(
      await screen.findByRole("button", { name: translate("projects:addProject") })
    );

    const dialog = await screen.findByRole("dialog");
    await userEvent.click(
      await within(dialog).findByRole("combobox", {
        name: translate("projects:createDialog.templateLabel"),
      })
    );
    await userEvent.click(await screen.findByRole("option", { name: "Sprint" }));
    expect(within(dialog).getByLabelText(translate("projects:description"))).toHaveValue(
      "Two weeks of work"
    );

    await userEvent.type(within(dialog).getByLabelText(translate("common:name")), "Fresh");
    await userEvent.click(
      within(dialog).getByRole("button", {
        name: translate("projects:createDialog.createProject"),
      })
    );

    await waitFor(() =>
      expect(sent).toMatchObject({
        name: "Fresh",
        description: "Two weeks of work",
        template_id: 4,
        is_template: false,
        initiative_id: INITIATIVE_ID,
      })
    );
  });

  it("drags nothing once the reader picks an order in the table", async () => {
    setItem(
      toolTableStorageKey(Tool.project, "order"),
      JSON.stringify({ grouping: [], sorting: [{ id: "name", desc: false }] })
    );
    const requests = stubList(Tool.project, [buildProject({ name: "Barovia Arc" })]);

    renderIndex(Tool.project);
    await screen.findByText("Barovia Arc");

    // The order this device kept carries over into the reader's view.
    await waitFor(() => expect(requests.at(-1)?.get("sort")).toBe("name"));
    expect(handles()).toHaveLength(0);
  });
});

describe("the contact index page", () => {
  it("makes a contact from a dialog of its own, which asks for no description", async () => {
    stubList(Tool.contact, []);
    let sent: Record<string, unknown> | undefined;
    server.use(
      communityHttp.post("/contacts", async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(buildContact({ id: 9, name: "Priya Shah" }));
      })
    );

    renderIndex(Tool.contact);
    await userEvent.click(
      await screen.findByRole("button", { name: copy(Tool.contact, "create") })
    );

    const dialog = await screen.findByRole("dialog");
    expect(
      within(dialog).queryByLabelText(translate("common:description"))
    ).not.toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText(translate("contacts:name")), "Priya Shah");
    await userEvent.click(
      within(dialog).getByRole("button", { name: copy(Tool.contact, "create") })
    );

    await waitFor(() =>
      expect(sent).toMatchObject({
        name: "Priya Shah",
        is_organization: false,
        initiative_id: INITIATIVE_ID,
      })
    );
    expect(sent).not.toHaveProperty("description");
  });
});
