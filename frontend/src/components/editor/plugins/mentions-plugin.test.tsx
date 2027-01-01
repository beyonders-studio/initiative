/**
 * The picker in a document: what each trigger puts in the text, and where.
 */
import { $createCodeNode, CodeNode } from "@lexical/code";
import { LexicalComposer } from "@lexical/react/LexicalComposer";
import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { ContentEditable } from "@lexical/react/LexicalContentEditable";
import { LexicalErrorBoundary } from "@lexical/react/LexicalErrorBoundary";
import { RichTextPlugin } from "@lexical/react/LexicalRichTextPlugin";
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  type ElementNode,
  type LexicalEditor,
} from "lexical";
import { useEffect } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { buildUserSummary } from "@/__tests__/factories";
import { renderPage } from "@/__tests__/helpers/render";
import type { SearchSuggestion } from "@/api/generated/initiativeAPI.schemas";
import { EntityMentionNode } from "@/components/editor/nodes/entity-mention-node";
import { MentionNode } from "@/components/editor/nodes/mention-node";
import { ReferenceEmbedNode } from "@/components/editor/nodes/reference-embed-node";

import { MentionsPlugin } from "./mentions-plugin";

const found = vi.hoisted(() => ({
  items: [] as SearchSuggestion[],
  asked: [] as { query: string; types?: string[] }[],
}));
vi.mock("@/hooks/useSearch", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useSearch")>()),
  useCommunityPickerSuggestions: (query: string, options: { types?: string[] }) => {
    found.asked.push({ query, types: options.types });
    return { items: found.items, isLoading: false, stale: false };
  },
}));
vi.mock("@/hooks/useUsers", async (importOriginal) => {
  const members = { data: { items: [buildUserSummary({ id: 4, display_name: "Ada" })] } };
  return {
    ...(await importOriginal<typeof import("@/hooks/useUsers")>()),
    useMemberSearch: () => members,
  };
});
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

const task: SearchSuggestion = { entity_type: "task", entity_id: 12, title: "Roll call" };

let editor!: LexicalEditor;
const Capture = () => {
  const [mounted] = useLexicalComposerContext();
  useEffect(() => {
    editor = mounted;
  }, [mounted]);
  return null;
};

const Page = ({ things = true }: { things?: boolean }) => (
  <LexicalComposer
    initialConfig={{
      namespace: "mentions-test",
      nodes: [CodeNode, EntityMentionNode, MentionNode, ReferenceEmbedNode],
      onError: (error) => {
        throw error;
      },
    }}
  >
    <RichTextPlugin
      contentEditable={<ContentEditable aria-label="body" />}
      ErrorBoundary={LexicalErrorBoundary}
    />
    <MentionsPlugin initiativeId={1} things={things} />
    <Capture />
  </LexicalComposer>
);

/** Write `text`, with the caret where its `|` is. */
const write = async (text: string, $block: () => ElementNode = $createParagraphNode) => {
  const box = await screen.findByLabelText("body");
  act(() => box.focus());
  await act(async () => {
    editor.update(() => {
      const caret = text.indexOf("|");
      const node = $createTextNode(text.replace("|", ""));
      $getRoot().clear().append($block().append(node));
      node.select(caret, caret);
    });
  });
};

/** The text, each mention and embed as its type and what it points at. */
const body = () =>
  editor.getEditorState().read(() =>
    $getRoot()
      .getAllTextNodes()
      .map((node) => node.getTextContent())
      .join("")
  );
const nodes = () => {
  const flat = (node: { type: string; children?: unknown[] }): Record<string, unknown>[] => [
    node,
    ...(node.children ?? []).flatMap((child) => flat(child as { type: string })),
  ];
  return flat(editor.getEditorState().toJSON().root).filter(
    ({ type }) => !["root", "paragraph", "text", "code"].includes(type as string)
  );
};

const pick = async (name: RegExp) => userEvent.click(await screen.findByRole("option", { name }));

beforeEach(() => {
  found.items = [];
  found.asked = [];
});

describe("mentions in a document", () => {
  it("names a person in place of what was typed", async () => {
    renderPage(Page);
    await write("ask @ad| today");
    await pick(/Ada/);
    await waitFor(() => expect(nodes()).toMatchObject([{ type: "mention", mentionUserId: 4 }]));
    expect(body()).toBe("ask  today");
  });

  it("links a thing, closing brackets and all", async () => {
    found.items = [{ ...task, entity_type: "project" }];
    renderPage(Page);
    await write("see [[Roll| call]] now");
    await pick(/Roll call/);
    await waitFor(() => expect(nodes()).toHaveLength(1));
    expect(body()).toBe("see  now");
    expect(found.asked.at(-1)?.query).toBe("Roll call");
  });

  it("shows a thing in full for ![[, whatever kind it is", async () => {
    found.items = [task];
    renderPage(Page);
    await write("![[Roll|");
    await pick(/Roll call/);
    await waitFor(() => expect(nodes()).toHaveLength(1));
    expect(editor.getEditorState().read(() => $getRoot().getFirstChild())).toBeInstanceOf(
      ReferenceEmbedNode
    );
    expect(body()).toBe("");
  });

  it("makes what [[ could not find, where its name was typed", async () => {
    renderPage(Page);
    await write("see [[Budget|");
    await pick(/^Create .Budget.$/);
    await userEvent.click(await screen.findByRole("button", { name: "make-it" }));
    await waitFor(() => expect(nodes()).toHaveLength(1));
    expect(body()).toBe("see ");
    expect(screen.queryByRole("button", { name: "make-it" })).toBeNull();
  });

  it("writes Markdown in the Markdown source, and nothing in other code", async () => {
    found.items = [task];
    renderPage(Page);
    await write("one\n#Roll|\ntwo", () => $createCodeNode("markdown"));
    await pick(/Roll call/);
    await waitFor(() => expect(body()).toContain("[[task:12|Roll call]]"));
    expect(nodes().filter(({ type }) => type !== "linebreak")).toEqual([]);

    await write("[[task:12 Roll|", () => $createCodeNode("markdown"));
    expect(screen.queryByRole("option")).toBeNull();
    await write("#Roll|", () => $createCodeNode("python"));
    expect(screen.queryByRole("option")).toBeNull();
  });

  it("puts an embed in the Markdown source on a line of its own", async () => {
    found.items = [task];
    renderPage(Page);
    await write("one\nSee ![[Roll| now\ntwo", () => $createCodeNode("markdown"));
    await pick(/Roll call/);
    await waitFor(() =>
      expect(editor.getEditorState().read(() => $getRoot().getTextContent())).toBe(
        "one\nSee \n\n![[task:12|Roll call]]\n\n now\ntwo"
      )
    );
  });

  it("leaves # alone where it isn't offered", async () => {
    found.items = [task];
    renderPage(() => <Page things={false} />);
    await write("#Roll|");
    expect(screen.queryByRole("option")).toBeNull();
  });
});
