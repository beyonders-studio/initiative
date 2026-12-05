/**
 * The summary through the path it takes in production: sandboxed module,
 * validator, scene. It draws whichever parts the server sent, in its own words.
 */
import { describe, expect, it } from "vitest";

import type { SummaryRead } from "@/api/generated/initiativeAPI.schemas";
import type { SceneNode, StackNode } from "@/ui/scene/sceneSpec";
import { validateScene } from "@/ui/scene/validateScene";

import { builtinWidgetSource } from "../registry";
import { renderInSandbox } from "../runtime/sandbox";
import { SAMPLE_NOW } from "../sampleData";

const draw = async (summary: SummaryRead | null, locale = "en"): Promise<SceneNode> => {
  const result = await renderInSandbox({
    source: builtinWidgetSource("summary") as string,
    data: { source: "summary", summary },
    config: {},
    slots: {},
    now: SAMPLE_NOW,
    locale,
  });
  if (!result.ok) throw new Error(JSON.stringify(result));
  const validation = validateScene(result.value);
  if (!validation.ok) throw new Error(JSON.stringify(validation));
  return validation.spec.scene;
};

const thing = { community_id: 3, kind: "wiki_page", id: 9, anchor: "next-steps" };

describe("summary widget", () => {
  it("asks for a thing before it has one", async () => {
    expect(await draw(null)).toMatchObject({ kind: "empty" });
  });

  it("draws the parts that arrive, its heading opening the thing", async () => {
    const scene = (await draw(
      {
        thing,
        name: "Plans",
        section_missing: true,
        fields: [
          { key: "priority", type: "text", value: "urgent" },
          { key: "due", type: "date", value: SAMPLE_NOW, late: true },
          { label: "Budget", type: "number", value: 12 },
          { key: "repeats", type: "boolean", value: true },
        ],
        board: [
          {
            label: "Doing",
            total: 40,
            cards: [{ title: "Late one", late: true, open: { ...thing, kind: "task" } }],
          },
        ],
      },
      "de"
    )) as StackNode;

    const [heading, missing, fields, board] = scene.children;
    expect(heading).toMatchObject({ kind: "text", text: "Plans", open: thing });
    expect(missing).toMatchObject({ kind: "text", tone: "warning" });
    expect(fields).toMatchObject({
      kind: "table",
      columns: [{ header: true }, {}, { header: true }, {}],
      rows: [
        {
          name0: "Priorität",
          value0: "Dringend",
          name1: "Fällig",
          value1: { format: "date", tone: "negative" },
        },
        { name0: "Budget", value0: 12, name1: "Wiederholt sich", value1: "Ja" },
      ],
    });
    expect(board).toMatchObject({
      kind: "board",
      columns: [{ total: 40, cards: [{ tone: "negative", open: { kind: "task", id: 9 } }] }],
    });
  });

  it("reads its words and checklist before its fields", async () => {
    const scene = (await draw({
      thing,
      name: "Task",
      text: { markdown: "What we agreed" },
      checklist: [{ text: "Ship it", done: true }],
      fields: [
        { key: "status", type: "text", value: "Doing" },
        { key: "priority", type: "text", value: "high" },
        { key: "type", type: "text", value: "Task" },
      ],
    })) as StackNode;
    const [heading, words, checklist, fields] = scene.children;
    expect(heading).toMatchObject({ kind: "text", text: "Task" });
    expect(words).toMatchObject({ kind: "rich", markdown: "What we agreed" });
    expect(checklist).toMatchObject({
      kind: "rich",
      doc: { root: { children: [{ type: "list", listType: "check" }] } },
    });
    // An odd field out leaves the rest of its row empty.
    expect(fields).toMatchObject({
      kind: "table",
      rows: [
        { name0: "Status", value0: "Doing", name1: "Priority", value1: "High" },
        { name0: "Type", value0: "Task", name1: "", value1: "" },
      ],
    });
  });

  it("leaves a sheet's empty cells empty", async () => {
    const scene = (await draw({
      thing: { ...thing, kind: "file" },
      name: "Budget",
      tables: [
        {
          title: "Sheet1",
          columns: [
            { name: "Item", type: "text" },
            { name: "Cost", type: "number" },
          ],
          rows: [
            ["Venue", 300],
            ["Snacks", null],
          ],
        },
      ],
    })) as StackNode;
    expect(scene.children.at(-1)).toMatchObject({
      kind: "table",
      rows: [
        { c0: "Venue", c1: 300 },
        { c0: "Snacks", c1: "" },
      ],
    });
  });
});
