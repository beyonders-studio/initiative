import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { $createParagraphNode, $createTextNode, $getRoot, type LexicalEditor } from "lexical";
import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import { Editor } from "@/components/editor/editor";

/**
 * `#` and the smart-chip picker, in a real document.
 *
 * Both are scoped to the document's own initiative, so a community full of matching
 * work can still answer nothing — and when it did, neither surface rendered
 * anything at all. A reader saw an unchanged caret and an empty box and
 * reasonably concluded the feature was broken. What is asserted here is that an
 * empty answer LOOKS like an answer.
 */

const suggestion = {
  entity_type: "task",
  entity_id: 12,
  title: "Ship the release",
  initiative_id: 7,
  tool: "project",
  tool_id: 3,
};

let editor!: LexicalEditor;

type Editable = HTMLElement & { __lexicalEditor: LexicalEditor };

/** The editor the page drew. */
const drawnEditor = () =>
  waitFor(() => {
    const root = document.querySelector<Editable>('[data-lexical-editor="true"]');
    expect(root).not.toBeNull();
    return (root as Editable).__lexicalEditor;
  });

function Harness({ subject, toolbar = false }: { subject?: string; toolbar?: boolean }) {
  return <Editor showToolbar={toolbar} initiativeId={7} subject={subject} supportsEntityMentions />;
}

/** Type into the document the way a person would, via the editor's own API —
 *  `userEvent` cannot drive a Lexical contenteditable under jsdom. */
function type(text: string) {
  act(() => editor.getRootElement()?.focus());
  act(() =>
    editor.update(
      () => {
        const paragraph = $createParagraphNode();
        const node = $createTextNode(text);
        paragraph.append(node);
        $getRoot().clear().append(paragraph);
        node.select(text.length, text.length);
      },
      { discrete: true }
    )
  );
}

describe("probe: # in a document", () => {
  it("says so when nothing in the initiative matches", async () => {
    server.use(communityHttp.get("/search/suggest", () => HttpResponse.json({ items: [] })));

    renderPage(Harness);
    editor = await drawnEditor();
    type("#zzz");

    // The answer, and why the answer might be empty when the community is not.
    await waitFor(
      () => expect(screen.getByText(/Nothing in this initiative/)).toBeInTheDocument(),
      {
        timeout: 4000,
      }
    );
    expect(screen.getByText(/Only things in this initiative/)).toBeInTheDocument();
  });

  it("does not answer for words it has not searched for yet", async () => {
    server.use(communityHttp.get("/search/suggest", () => HttpResponse.json({ items: [] })));

    renderPage(Harness);
    editor = await drawnEditor();
    type("#a");
    await waitFor(() => expect(screen.getByText(/matches “a”/)).toBeInTheDocument(), {
      timeout: 4000,
    });

    // The answer for "a" is still on screen while "zzz" waits out the debounce.
    type("#zzz");
    await waitFor(() => expect(screen.queryByText(/matches “a”/)).not.toBeInTheDocument());
    expect(screen.queryByText(/matches “zzz”/)).not.toBeInTheDocument();
    expect(screen.getByText("Searching…")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText(/matches “zzz”/)).toBeInTheDocument(), {
      timeout: 4000,
    });
  });
});

describe("a page does not point at itself", () => {
  /** The page the link would open is the page the words are on. The server is
   *  what leaves it out — asked before `limit`, so a picker wanting five rows
   *  is offered five — and this is the half that asks. */
  it("names what is being written in, so it is not offered", async () => {
    const asked: (string | null)[] = [];
    server.use(
      communityHttp.get("/search/suggest", ({ request }) => {
        asked.push(new URL(request.url).searchParams.get("subject"));
        return HttpResponse.json({ items: [] });
      })
    );

    renderPage(() => <Harness subject="file:42" />);
    editor = await drawnEditor();
    type("#ship");

    await waitFor(() => expect(asked).toContain("file:42"), { timeout: 4000 });
  });

  it("asks for everything when there is nothing to be written in yet", async () => {
    const asked: (string | null)[] = [];
    server.use(
      communityHttp.get("/search/suggest", ({ request }) => {
        asked.push(new URL(request.url).searchParams.get("subject"));
        return HttpResponse.json({ items: [suggestion] });
      })
    );

    renderPage(() => <Harness />);
    editor = await drawnEditor();
    type("#ship");

    await waitFor(() => expect(screen.getByText("Ship the release")).toBeInTheDocument(), {
      timeout: 4000,
    });
    expect(asked.every((value) => value === null)).toBe(true);
  });
});

describe("the Insert tab on a phone", () => {
  it("holds links, chips, embeds and widgets in one menu", async () => {
    server.use(communityHttp.get("/search/suggest", () => HttpResponse.json({ items: [] })));
    renderPage(() => <Harness toolbar />);
    editor = await drawnEditor();
    await userEvent.click(await screen.findByRole("tab", { name: "Insert" }));
    await userEvent.click(screen.getByRole("button", { name: "Add from Initiative" }));
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
      "Smart link",
      "Smart chip",
      "Embed",
      "Widget",
    ]);
    await userEvent.click(screen.getByRole("menuitem", { name: "Smart link" }));
    expect(await screen.findByRole("menuitem", { name: "Mention someone" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "Link an item" })).toBeInTheDocument();
  });
});
