/**
 * A tool plug-in's row on its own page: the tool's own drawn as every tool's
 * page (its header, its chest with its declared actions as buttons, its tags),
 * the rows of each item table under it, each with its menu, and the dialog
 * that adds one; an item drawn from its table's declared detail, with what
 * every tool's items have (archiving, deleting and its declared actions),
 * each offered only where the row's `can` allows it and sent to the universal
 * route with the row's own kind.
 */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import {
  buildTagSummary,
  buildToolPlugin,
  buildToolRowRead,
  ownerCan,
  readerCan,
  shelfDefinition,
  TOOL_PLUGIN_UID,
} from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import type { PluginToolRowRead, ToolCan } from "@/api/generated/initiativeAPI.schemas";

import { ToolPluginRowPage } from "./ToolPluginRowPage";

const CLASSICS = buildTagSummary({ id: 99, name: "Classics" });

const uid = TOOL_PLUGIN_UID.toLowerCase();
const shelf = `shelf.${uid}`;
const book = `book.${uid}`;

const field = (key: string) => ({ type: "field", props: { field: key } });

/** The shelf, its page's header placing what it is about under its name, and
 *  a book's card its tags. */
const definition = () => {
  const made = shelfDefinition();
  made.tool.layouts.detail.header.push(field("about") as never);
  made.tool.items[0].layouts.lists[0].card.children.push(field("tags"));
  return made;
};

/** The page of `kind`'s row as the URL names it: the shelf's 5, or book 8. */
const open = (kind: string) =>
  renderPage(ToolPluginRowPage, {
    initialRoute: "/c/$communityId/i/$initiativeId/t/$kind/$rowId",
    routeParams: {
      communityId: "1",
      initiativeId: "3",
      kind,
      rowId: String(kind === book ? 8 : 5),
    },
  });

/** A page of rows, as the list route answers. */
const page = (items: PluginToolRowRead[]) => ({
  items,
  total_count: items.length,
  page: 1,
  page_size: 0,
  has_next: false,
  has_prev: false,
});

/** The page of one row, the shelf's 5 or book 8 on it, of the shelf as
 *  `definition` declares it, with `tool` over its tool block. */
const show = (kind: string, overrides: Partial<PluginToolRowRead> = {}, tool: object = {}) => {
  const rowId = kind === shelf ? 5 : 8;
  const declared = definition();
  Object.assign(declared.tool, tool);
  server.use(
    communityHttp.get("/plugins", () =>
      HttpResponse.json({ items: [buildToolPlugin({ definition: declared })] })
    ),
    communityHttp.get(`/plugin-tools/${kind}/${rowId}`, () =>
      HttpResponse.json(
        buildToolRowRead({
          kind,
          id: rowId,
          initiative_id: 3,
          parent_id: kind === shelf ? null : 5,
          name: kind === shelf ? "Novels" : "Middlemarch",
          ...overrides,
        })
      )
    ),
    communityHttp.get(`/plugin-tools/${book}`, () => HttpResponse.json(page([])))
  );
  return open(kind);
};

/** Middlemarch on the shelf, 200 of its 800 pages read. */
const middlemarch = (overrides: Partial<PluginToolRowRead> = {}) =>
  buildToolRowRead({
    kind: book,
    id: 8,
    initiative_id: 3,
    parent_id: 5,
    name: "Middlemarch",
    fields: { pages: 800, read: 200 },
    ...overrides,
  });

describe("ToolPluginRowPage", () => {
  it("draws the row as every tool's page, and lists the items under it", async () => {
    show(shelf, { fields: { about: "Long ones" } });
    server.use(
      communityHttp.get(`/plugin-tools/${book}`, ({ request }) =>
        HttpResponse.json(
          page(
            new URL(request.url).searchParams.get("parent_id") === "5"
              ? [middlemarch({ tags: [CLASSICS] })]
              : []
          )
        )
      )
    );

    expect(await screen.findByRole("heading", { name: "Novels" })).toBeInTheDocument();
    // What it is about, under its name, as words to read.
    expect(await screen.findByText("Long ones")).toBeInTheDocument();
    // Its breadcrumb leads back to the tool's list.
    expect(screen.getByRole("link", { name: "Reading" })).toHaveAttribute(
      "href",
      `/c/1/i/3/t/${shelf}`
    );
    // The books under it, each as the book table's card draws it.
    expect(await screen.findByRole("link", { name: "Middlemarch" })).toHaveAttribute(
      "href",
      `/c/1/i/3/t/${book}/8`
    );
    // Its count large, in the bar its list draws.
    expect(screen.getByText("/ 800")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Classics" })).toHaveAttribute("href", "/c/1/tags/99");
  });

  it("draws the row and its items as the places they are listed in laid them out", async () => {
    const changed = "2026-11-01T00:00:00Z";
    const name = field("name");
    show(shelf, { fields: { about: "Long ones" } });
    server.use(
      communityHttp.get(`/plugin-tools/${book}`, () => HttpResponse.json(page([middlemarch()]))),
      communityHttp.get("/layouts", ({ request }) => {
        const params = new URL(request.url).searchParams;
        // The shelves' page, as their initiative changed it: its name alone.
        if (params.get("tool") === shelf && params.get("initiative_id") === "3") {
          return HttpResponse.json({
            can_configure: false,
            layouts: [
              {
                kind: shelf,
                definition: { header: [name], main: [], side: [] },
                updated_at: changed,
              },
            ],
          });
        }
        // The books' grid under this shelf, as it changed it: their names alone.
        if (params.get("tool") === book && params.get("tool_id") === "5") {
          return HttpResponse.json({
            can_configure: false,
            layouts: [
              {
                kind: "grid",
                is_default: true,
                hidden: false,
                definition: { card: { type: "card", children: [name] } },
                updated_at: changed,
              },
            ],
          });
        }
        return HttpResponse.json({ can_configure: false, layouts: [] });
      })
    );

    expect(await screen.findByRole("heading", { name: "Novels" })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText("Long ones")).not.toBeInTheDocument());
    expect(await screen.findByRole("link", { name: "Middlemarch" })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText("/ 800")).not.toBeInTheDocument());
  });

  it("offers a retry when the installs can't be read", async () => {
    let fail = true;
    server.use(
      communityHttp.get("/plugins", () =>
        fail
          ? HttpResponse.json({ detail: "x" }, { status: 500 })
          : HttpResponse.json({ items: [buildToolPlugin()] })
      ),
      communityHttp.get(`/plugin-tools/${shelf}/5`, () =>
        HttpResponse.json(
          buildToolRowRead({ kind: shelf, id: 5, initiative_id: 3, name: "Novels" })
        )
      )
    );
    open(shelf);

    expect(
      await screen.findByText("This community's tools couldn't be loaded.")
    ).toBeInTheDocument();
    expect(screen.queryByText("This isn't here")).not.toBeInTheDocument();
    fail = false;
    await userEvent.setup().click(screen.getByRole("button", { name: /try again|retry/i }));
    expect(await screen.findByRole("heading", { name: "Novels" })).toBeInTheDocument();
  });

  it("says so where no installed tool has the kind", async () => {
    open("nothing.here");

    expect(await screen.findByText("This isn't here")).toBeInTheDocument();
  });

  it("adds an item under it, sending only the fields the person set", async () => {
    let sent: unknown = null;
    server.use(
      communityHttp.post(`/plugin-tools/${book}`, async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json(middlemarch({ id: 9, name: "Persuasion" }));
      })
    );
    show(shelf, { can: ownerCan() });
    const user = userEvent.setup();

    // From the chest, as from the empty list.
    await user.click((await screen.findAllByRole("button", { name: "Add Book" }))[0]);
    const dialog = await screen.findByRole("dialog");
    const add = within(dialog).getByRole("button", { name: "Add Book" });
    expect(add).toBeDisabled();
    // Each field starts as the server would start it: a counter at its least.
    const read = within(dialog).getByRole("group", { name: "Read" });
    expect(within(read).getByRole("spinbutton")).toHaveValue(0);
    await user.type(within(dialog).getByRole("textbox", { name: "Name" }), "Persuasion");
    const pages = within(dialog).getByRole("group", { name: "Pages" });
    await user.type(within(pages).getByRole("spinbutton"), "474");
    await user.click(add);

    await waitFor(() =>
      expect(sent).toEqual({ name: "Persuasion", parent_id: 5, fields: { pages: 474 }, people: {} })
    );
  });

  it("offers each item's menu: full screen, editing, duplicating and deleting it", async () => {
    const sent: string[] = [];
    show(shelf, { can: ownerCan() });
    server.use(
      communityHttp.get(`/plugin-tools/${book}`, () =>
        HttpResponse.json(page([middlemarch({ can: ownerCan() })]))
      ),
      communityHttp.get(`/plugin-tools/${book}/8`, () =>
        HttpResponse.json(middlemarch({ can: ownerCan() }))
      ),
      communityHttp.post(`/plugin-tools/${book}/8/duplicate`, () => {
        sent.push("duplicate");
        return HttpResponse.json(middlemarch({ id: 9 }));
      }),
      communityHttp.delete(`/plugin-tools/${book}/8`, () => {
        sent.push("delete");
        return new HttpResponse(null, { status: 204 });
      })
    );
    const user = userEvent.setup();
    // The card's menu, after the one beside the shelf's name.
    const menu = async () =>
      user.click(
        (await screen.findAllByRole("button", { name: "More actions" })).at(-1) as HTMLElement
      );

    await screen.findByRole("link", { name: "Middlemarch" });
    await menu();
    expect((await screen.findAllByRole("menuitem")).map((item) => item.textContent)).toEqual([
      "Open",
      "Open in new tab",
      "Open full screen",
      "Edit Book",
      "Duplicate",
      "Version history",
      "Subscribe",
      "Copy link",
      "Archive",
      "Delete",
    ]);
    // Edited in a dialog, drawn as its page is.
    await user.click(screen.getByRole("menuitem", { name: "Edit Book" }));
    const dialog = await screen.findByRole("dialog");
    expect(
      within(within(dialog).getByRole("group", { name: "Pages" })).getByRole("spinbutton")
    ).toHaveValue(800);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await menu();
    await user.click(await screen.findByRole("menuitem", { name: "Duplicate" }));
    await waitFor(() => expect(sent).toEqual(["duplicate"]));

    await menu();
    await user.click(await screen.findByRole("menuitem", { name: "Delete" }));
    // Nothing goes until it is confirmed.
    const confirm = await screen.findByRole("alertdialog");
    expect(sent).toEqual(["duplicate"]);
    await user.click(within(confirm).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(sent).toEqual(["duplicate", "delete"]));
  });

  it("leaves copying, putting away, deleting and ordering another shelf's item to that shelf", async () => {
    show(shelf, { can: ownerCan() });
    server.use(
      communityHttp.get(`/plugin-tools/${book}`, () =>
        HttpResponse.json(page([middlemarch({ can: ownerCan(), parent_id: 6 })]))
      )
    );
    const user = userEvent.setup();

    await screen.findByRole("link", { name: "Middlemarch" });
    expect(screen.getByRole("button", { name: "Drag to reorder" })).toBeDisabled();
    await user.click(screen.getAllByRole("button", { name: "More actions" }).at(-1) as HTMLElement);
    expect((await screen.findAllByRole("menuitem")).map((item) => item.textContent)).toEqual([
      "Open",
      "Open in new tab",
      "Open full screen",
      "Edit Book",
      "Version history",
      "Subscribe",
      "Copy link",
    ]);
  });
});

describe("a tool plug-in's actions", () => {
  it("asks for an action's params, each started as a new row's field, and runs it once", async () => {
    let sent: unknown = null;
    let runs = 0;
    server.use(
      communityHttp.post(`/plugin-tools/${shelf}/5/actions/rate`, async ({ request }) => {
        runs += 1;
        sent = await request.json();
        await delay(200);
        return HttpResponse.json(buildToolRowRead({ kind: shelf, id: 5, initiative_id: 3 }));
      })
    );
    show(
      shelf,
      { can: ownerCan() },
      {
        fields: [
          ...shelfDefinition().tool.fields,
          { key: "goal", name: { en: "Goal" }, kind: "number", default: 12 },
          { key: "stars", name: { en: "Stars" }, kind: "counter", counter: { initial: "goal" } },
          { key: "tint", name: { en: "Tint" }, kind: "color", default: "random" },
          { key: "owned", name: { en: "Owned" }, kind: "checkbox" },
        ],
        actions: [
          {
            id: "rate",
            name: { en: "Rate" },
            on: "shelf",
            params: ["about", "stars", "tint", "owned"],
            write: "{set: params}",
          },
        ],
      }
    );
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Rate" }));
    const dialog = await screen.findByRole("alertdialog");
    // Each param is named by its declared name.
    expect(within(dialog).getByRole("checkbox", { name: "Owned" })).not.toBeChecked();
    await user.type(within(dialog).getByRole("textbox", { name: "About" }), "Long ones");
    await user.click(within(dialog).getByRole("button", { name: "Rate" }));

    // While it runs, it can't be run again.
    await waitFor(() => expect(within(dialog).getAllByRole("button").at(-1)).toBeDisabled());
    await user.click(within(dialog).getAllByRole("button").at(-1) as HTMLElement);
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(runs).toBe(1);
    // A counter starts at the field it names, a colour the server picks is none
    // yet and a checkbox is off; each is sent unchanged.
    expect(sent).toEqual({
      fields: { about: "Long ones", stars: 12, tint: null, owned: false },
      people: {},
    });
  });

  it("can't run an action again while it runs", async () => {
    let runs = 0;
    server.use(
      communityHttp.post(`/plugin-tools/${shelf}/5/actions/bump`, async () => {
        runs += 1;
        await delay(300);
        return HttpResponse.json(buildToolRowRead({ kind: shelf, id: 5, initiative_id: 3 }));
      })
    );
    show(
      shelf,
      { can: ownerCan() },
      { actions: [{ id: "bump", name: { en: "Bump" }, on: "shelf", write: "null" }] }
    );
    const user = userEvent.setup();

    const bump = await screen.findByRole("button", { name: "Bump" });
    await user.click(bump);
    await waitFor(() => expect(bump).toBeDisabled());
    await user.click(bump);
    await waitFor(() => expect(runs).toBe(1));
  });
});

describe("a tool plug-in's row and its items", () => {
  const ARCHIVED = "2026-11-03T00:00:00Z";

  // A book is shared as its tool is, so it has no access settings of its own;
  // its page's layout places no actions, so they head the page. Whoever can
  // change a row reads its history. The tool's own row is archived from its
  // chest, and shared and deleted from its settings.
  it.each<[string, string, ToolCan, string | null, string[], string, string]>([
    [
      "a book's owner everything",
      book,
      ownerCan(),
      null,
      ["Duplicate", "Version history", "Subscribe", "Copy link", "Archive", "Delete"],
      "Archive",
      `POST archive/${book}/8`,
    ],
    [
      "whoever may add to a book's tool deleting it",
      book,
      ownerCan({ delete: false, edit: false }),
      null,
      ["Duplicate", "Subscribe", "Copy link", "Delete"],
      "Delete",
      `DELETE plugin-tools/${book}/8`,
    ],
  ])("offers %s, sent by its kind", async (_who, kind, can, archivedAt, offered, pick, asked) => {
    const sent: string[] = [];
    server.use(
      communityHttp.post("/:route/:kind/:id", ({ params }) => {
        sent.push(`POST ${params.route}/${params.kind}/${params.id}`);
        return HttpResponse.json({
          entity_type: params.kind,
          entity_id: Number(params.id),
          archived_at: params.route === "archive" ? ARCHIVED : null,
        });
      }),
      communityHttp.delete("/plugin-tools/:kind/:id", ({ params }) => {
        sent.push(`DELETE plugin-tools/${params.kind}/${params.id}`);
        return new HttpResponse(null, { status: 204 });
      })
    );
    show(kind, { can, archived_at: archivedAt });
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Actions" }));
    const items = await screen.findAllByRole("menuitem");
    expect(items.map((item) => item.textContent)).toEqual(offered);
    await user.click(screen.getByRole("menuitem", { name: pick }));
    if (pick === "Delete") {
      // Nothing is deleted until it is confirmed.
      const dialog = await screen.findByRole("alertdialog");
      expect(sent).toEqual([]);
      await user.click(within(dialog).getByRole("button", { name: "Delete" }));
    }

    await waitFor(() => expect(sent).toEqual([asked]));
  });

  it("shows a reader the row and its tags, and offers nothing to change", async () => {
    show(shelf, { can: readerCan(), tags: [CLASSICS] });

    expect(await screen.findByText("Classics")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Settings" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add Book" })).not.toBeInTheDocument();
    // The comment box's own is the only one.
    for (const box of screen.queryAllByRole("combobox")) {
      expect(box).toHaveAccessibleName(/^Text style/);
    }
  });

  it("shows a reader an item's fields, each in its kind's look, and why", async () => {
    show(book, {
      can: readerCan(),
      fields: { read: 40, pages: 300, status: "done", cover: "#336699" },
    });

    expect(await screen.findByRole("heading", { name: "Middlemarch" })).toBeInTheDocument();
    expect(screen.getByText("300")).toBeInTheDocument();
    expect(screen.getByText("Read", { selector: "span" })).toBeInTheDocument();
    expect(screen.getByText("#336699")).toBeInTheDocument();
    expect(screen.getByText("You can read this, but not change it.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Actions" }));
    expect((await screen.findAllByRole("menuitem")).map((item) => item.textContent)).toEqual([
      "Subscribe",
      "Copy link",
    ]);
  });

  it("gives a writer each declared field's editor, holding the row's value", async () => {
    show(book, { can: ownerCan(), fields: { pages: 474, status: "unread" } });

    const pages = await screen.findByRole("group", { name: "Pages" });
    expect(within(pages).getByRole("spinbutton")).toHaveValue(474);
    expect(screen.getByRole("group", { name: "Status" })).toBeInTheDocument();
  });

  it("gives a writer the fields its page places past the header, under the header", async () => {
    // As shipped, the shelf's page places what it is about in its main column.
    show(
      shelf,
      { can: ownerCan(), fields: { about: "Long ones" } },
      {
        layouts: shelfDefinition().tool.layouts,
      }
    );

    const about = await screen.findByRole("group", { name: "About" });
    expect(within(about).getByRole("textbox")).toHaveValue("Long ones");
  });

  it("tags the row, saved on its own change", async () => {
    let sent: unknown = null;
    const row = (tags: (typeof CLASSICS)[]) =>
      buildToolRowRead({ kind: shelf, id: 5, initiative_id: 3, name: "Novels", tags });
    show(shelf, { can: ownerCan() });
    server.use(
      communityHttp.get("/tags", () => HttpResponse.json({ items: [CLASSICS] })),
      communityHttp.patch(`/plugin-tools/${shelf}/5`, async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json(row([CLASSICS]));
      }),
      communityHttp.get(`/plugin-tools/${shelf}/5`, () =>
        HttpResponse.json(row(sent ? [CLASSICS] : []))
      )
    );
    const user = userEvent.setup();

    // The chest's tags, beside its status.
    const picker = (await screen.findAllByRole("combobox")).find(
      (box) => box.getAttribute("aria-label") !== "Status"
    ) as HTMLElement;
    await user.click(picker);
    await user.click(await screen.findByRole("option", { name: "Classics" }));

    await waitFor(() => expect(sent).toEqual({ tags: [{ tag_id: 99 }] }));
  });
});

describe("a counter on its row's page", () => {
  /** A book on the shelf, its pages read counted in the bar its list draws,
   *  on its cover's colour. */
  const novel = (id: number, name: string) =>
    middlemarch({ id, name, fields: { pages: 800, read: 200, cover: "#1e3a8a" }, can: ownerCan() });

  it("is drawn in its list's look, and full screen as its row, stepping to the rows beside it", async () => {
    const { router } = show(book, novel(8, "Middlemarch"));
    server.use(
      communityHttp.get(`/plugin-tools/${book}`, () =>
        HttpResponse.json(page([novel(7, "Emma"), novel(8, "Middlemarch"), novel(9, "Persuasion")]))
      ),
      communityHttp.get(`/plugin-tools/${book}/9`, () => HttpResponse.json(novel(9, "Persuasion")))
    );
    const user = userEvent.setup();

    // A bar, as the list's `displays` say, not a box for a number.
    expect(await screen.findByText("/ 800")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Open Read full screen" }));
    const full = await screen.findByRole("dialog");
    expect(within(full).getByRole("heading", { name: "Middlemarch" })).toBeInTheDocument();
    expect(full.firstElementChild).toHaveStyle({ background: "#1e3a8a" });
    expect(await within(full).findByText("2 / 3")).toBeInTheDocument();
    expect(router.state.location.search).toEqual({ focus: "read" });

    await user.click(within(full).getByRole("button", { name: "Next counter" }));
    await waitFor(() => expect(router.state.location.pathname).toMatch(/\/9$/));
    expect(router.state.location.search).toEqual({ focus: "read" });
    expect(
      await within(await screen.findByRole("dialog")).findByRole("heading", { name: "Persuasion" })
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Exit full screen" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(router.state.location.search).toEqual({});
  });

  it("names the row it is an item of in its crumb", async () => {
    server.use(
      communityHttp.get(`/plugin-tools/${shelf}/5`, () =>
        HttpResponse.json(
          buildToolRowRead({ kind: shelf, id: 5, initiative_id: 3, name: "Novels" })
        )
      )
    );
    show(book, novel(8, "Middlemarch"));

    expect(await screen.findByRole("link", { name: "Novels" })).toBeInTheDocument();
  });

  it("steps through the step route on its page and full screen, each step counting", async () => {
    const steps: unknown[] = [];
    let read = 200;
    server.use(
      communityHttp.post(`/plugin-tools/${book}/8/step`, async ({ request }) => {
        const step = (await request.json()) as { down?: boolean };
        steps.push(step);
        read += step.down ? -1 : 1;
        return HttpResponse.json({
          ...novel(8, "Middlemarch"),
          fields: { ...novel(8, "").fields, read },
        });
      }),
      communityHttp.patch(`/plugin-tools/${book}/8`, () => {
        throw new Error("a step is not a save");
      })
    );
    show(book, novel(8, "Middlemarch"));
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Step Read up" }));
    await waitFor(() => expect(steps).toEqual([{ field: "read" }]));
    await user.click(screen.getByRole("button", { name: "Open Read full screen" }));
    const full = await screen.findByRole("dialog");
    await user.click(within(full).getByRole("button", { name: "Step Middlemarch down" }));

    await waitFor(() => expect(steps).toEqual([{ field: "read" }, { field: "read", down: true }]));
  });

  it("opens full screen for a reader, who watches it and steps nothing", async () => {
    show(book, { ...novel(8, "Middlemarch"), can: readerCan() });
    const user = userEvent.setup();

    expect(await screen.findByText("/ 800")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Step Read up" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Open Read full screen" }));
    const full = await screen.findByRole("dialog");
    expect(within(full).getByRole("heading", { name: "Middlemarch" })).toBeInTheDocument();
    expect(within(full).getByText("/ 800")).toBeInTheDocument();
    expect(within(full).queryByRole("button", { name: /^Step / })).not.toBeInTheDocument();
  });
});
