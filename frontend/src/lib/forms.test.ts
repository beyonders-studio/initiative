import { describe, expect, it } from "vitest";

import {
  buildFormQuestion,
  buildFormSection,
  buildFormVersion,
  buildPropertyOption,
} from "@/__tests__/factories";
import { MetadataType } from "@/api/generated/initiativeAPI.schemas";

import {
  draftOf,
  draftPayload,
  draftProblem,
  draftResponse,
  missingRequired,
  newQuestion,
  questionTypes,
  shownSections,
} from "./forms";

const choice = () =>
  buildFormQuestion({
    key: "guest",
    definition: {
      id: 2,
      name: "Bringing a guest?",
      type: MetadataType.select,
      options: [
        buildPropertyOption({ value: "yes", label: "Yes" }),
        buildPropertyOption({ value: "no", label: "No" }),
      ],
    },
  });

describe("what a form asks", () => {
  it("asks every kind of answer people define, but a file on a community form", () => {
    expect(questionTypes(4)).toContain(MetadataType.file);
    expect(questionTypes(null)).not.toContain(MetadataType.file);
    // A plug-in's own kinds are never asked.
    for (const type of [MetadataType.link, MetadataType.badge, MetadataType.json]) {
      expect(questionTypes(4)).not.toContain(type);
    }
  });

  it("requires only the questions of the sections the answers show", () => {
    const name = buildFormQuestion({ key: "name", required: true });
    const guestName = buildFormQuestion({ key: "guestName", required: true });
    const sections = [
      buildFormSection({ questions: [name, choice()] }),
      buildFormSection({
        show_when: { question: "guest", options: ["yes"] },
        questions: [guestName],
      }),
    ];
    expect(shownSections(sections, { guest: "no" })).toEqual([sections[0]]);
    expect(missingRequired(sections, { name: "Ada", guest: "no" })).toEqual([]);
    expect(missingRequired(sections, { name: "Ada", guest: "yes" })).toEqual([guestName]);
    // An unticked box is no answer to a required one.
    expect(missingRequired([buildFormSection({ questions: [name] })], { name: false })).toEqual([
      name,
    ]);
  });

  it("hides a section shown on an answer in a hidden one, as the server does", () => {
    const dietary = buildFormQuestion({
      key: "dietary",
      required: true,
      definition: {
        id: 3,
        name: "Any needs?",
        type: MetadataType.select,
        options: [buildPropertyOption({ value: "some", label: "Some" })],
      },
    });
    const needs = buildFormQuestion({ key: "needs", required: true });
    const sections = [
      buildFormSection({ questions: [choice()] }),
      buildFormSection({
        show_when: { question: "guest", options: ["yes"] },
        questions: [dietary],
      }),
      buildFormSection({
        show_when: { question: "dietary", options: ["some"] },
        questions: [needs],
      }),
    ];
    // The guest's needs were given before the guest was taken back.
    const answers = { guest: "no", dietary: "some" };

    expect(shownSections(sections, answers)).toEqual([sections[0]]);
    expect(missingRequired(sections, answers)).toEqual([]);
    expect(shownSections(sections, { guest: "yes", dietary: "some" })).toEqual(sections);
  });
});

describe("answering while an item is added", () => {
  it("finishes the reader's saved draft with what changed, and a new one with every answer", () => {
    const name = buildFormQuestion({ key: "name" });
    const note = buildFormQuestion({ key: "note" });
    const version = buildFormVersion({ sections: [buildFormSection({ questions: [name, note] })] });
    const held = { name: "Ada", note: "Late" };
    const subject = { kind: "task", id: 4 };

    expect(
      draftResponse(
        { version, answers: { ...held, note: "" }, saved: { id: 9, answers: held } },
        subject
      )
    ).toEqual({ answers: [], removed: [note.definition.id], submit: true });
    expect(draftResponse({ version, answers: held }, subject)).toEqual({
      answers: [
        { property_id: name.definition.id, value: "Ada" },
        { property_id: note.definition.id, value: "Late" },
      ],
      removed: [],
      submit: true,
      subject,
    });
  });
});

describe("the builder's draft", () => {
  it("saves each question under the key it was given, without its definition's id", () => {
    const sections = draftOf([
      buildFormSection({
        key: "s1",
        title: " Welcome ",
        questions: [
          buildFormQuestion({
            key: "q1",
            required: true,
            help: " Your full name ",
            definition: { id: 41, name: " Name ", type: MetadataType.text },
          }),
          choice(),
        ],
      }),
    ]);
    const payload = draftPayload(sections);

    expect(payload.sections).toEqual([
      {
        key: "s1",
        title: "Welcome",
        description: "",
        show_when: null,
        questions: [
          {
            key: "q1",
            required: true,
            help: "Your full name",
            definition: {
              name: "Name",
              type: MetadataType.text,
              options: null,
              currency: null,
              counter: null,
              color: null,
            },
          },
          {
            key: "guest",
            required: false,
            help: "",
            definition: {
              name: "Bringing a guest?",
              type: MetadataType.select,
              options: [
                { value: "yes", label: "Yes", color: null },
                { value: "no", label: "No", color: null },
              ],
              currency: null,
              counter: null,
              color: null,
            },
          },
        ],
      },
    ]);
  });

  it("drops a condition that no longer holds rather than send it", () => {
    const guest = draftOf([buildFormSection({ questions: [choice()] })])[0];
    const shown = {
      ...draftOf([buildFormSection({ key: "later", questions: [buildFormQuestion()] })])[0],
      show_when: { question: "guest", options: ["yes", "maybe"] },
    };
    // An option the question no longer offers is left out.
    expect(draftPayload([guest, shown]).sections[1].show_when).toEqual({
      question: "guest",
      options: ["yes"],
    });
    // Moved above the question it was shown on, it is always shown.
    expect(draftPayload([shown, guest]).sections[0].show_when).toBeNull();
  });

  it("waits to save until every question is written and every choice has an option", () => {
    const written = { ...newQuestion(), definition: { ...newQuestion().definition, name: "Why?" } };
    const section = { key: "s", title: "", description: "", show_when: null, questions: [written] };
    expect(draftProblem([section])).toBeNull();
    expect(draftProblem([{ ...section, questions: [newQuestion()] }])).toBe("unwritten");
    const emptyChoice = newQuestion(MetadataType.select);
    emptyChoice.definition.name = "Pick one";
    expect(draftProblem([{ ...section, questions: [emptyChoice] }])).toBe("noOptions");
  });
});
