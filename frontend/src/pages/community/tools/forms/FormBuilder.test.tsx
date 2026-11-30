import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import {
  buildForm,
  buildFormQuestion,
  buildFormSection,
  buildFormVersion,
} from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import { type FormDraftUpdate, MetadataType } from "@/api/generated/initiativeAPI.schemas";

import { FormBuilder } from "./FormBuilder";

/** A form whose draft asks one question, and the drafts the builder saves. */
const showBuilder = () => {
  const form = buildForm({ id: 7, current_version_id: null, draft_version_id: 20 });
  const draft = buildFormVersion({
    id: 20,
    form_id: 7,
    version_number: null,
    published_at: null,
    sections: [
      buildFormSection({
        key: "section-a",
        questions: [
          buildFormQuestion({
            key: "question-a",
            required: true,
            definition: { id: 55, name: "Venue", type: MetadataType.text },
          }),
        ],
      }),
    ],
  });
  const saved: FormDraftUpdate[] = [];
  server.use(
    communityHttp.get("/forms/:formId/versions/:versionId", () => HttpResponse.json(draft)),
    communityHttp.put("/forms/:formId/draft", async ({ request }) => {
      const body = (await request.json()) as FormDraftUpdate;
      saved.push(body);
      return HttpResponse.json({ ...draft, sections: draft.sections });
    })
  );
  renderPage(() => <FormBuilder form={form} />);
  return saved;
};

describe("the form builder", () => {
  it("saves the whole draft, each question under the key it keeps", async () => {
    const user = userEvent.setup();
    const saved = showBuilder();

    const question = await screen.findByDisplayValue("Venue");
    await user.type(question, " name");
    await user.click(screen.getByRole("button", { name: "Add question" }));
    const fresh = screen.getAllByRole("textbox", { name: "Question" }).at(-1);
    if (!fresh) throw new Error("no new question");
    await user.type(fresh, "Date");

    await waitFor(() => expect(saved.length).toBeGreaterThan(0), { timeout: 3000 });
    const [section] = saved.at(-1)?.sections ?? [];
    expect(section.key).toBe("section-a");
    const [kept, added] = section.questions ?? [];
    // The question written before keeps its key; the server matches its
    // definition by it, so no id is sent.
    expect(kept).toEqual({
      key: "question-a",
      required: true,
      help: "",
      definition: {
        name: "Venue name",
        type: MetadataType.text,
        options: null,
        currency: null,
        counter: null,
        color: null,
      },
    });
    // A new one is given a key of its own when it is added.
    expect(added.key).toMatch(/^[0-9a-f-]{36}$/);
    expect(added.definition).toEqual({
      name: "Date",
      type: MetadataType.text,
      options: null,
      currency: null,
      counter: null,
      color: null,
    });
  });

  it("holds the save while a question is still unwritten", async () => {
    const user = userEvent.setup();
    const saved = showBuilder();

    await screen.findByDisplayValue("Venue");
    await user.click(screen.getByRole("button", { name: "Add question" }));

    expect(
      await screen.findByText("Write every question to save your changes.")
    ).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 1000));
    expect(saved).toEqual([]);
  });

  it("holds the save while a counter's settings don't hold", async () => {
    const user = userEvent.setup();
    const saved = showBuilder();

    await screen.findByDisplayValue("Venue");
    await user.click(screen.getByRole("combobox", { name: "Type" }));
    await user.click(await screen.findByRole("option", { name: "Counter" }));
    await user.type(screen.getByRole("spinbutton", { name: "Minimum" }), "5");
    await user.type(screen.getByRole("spinbutton", { name: "Maximum" }), "1");

    expect(
      await screen.findByText("Fix every counter's settings to save your changes.")
    ).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 1000));
    // Nothing the server would refuse is sent.
    const counters = saved.map((body) => body.sections[0].questions?.[0].definition.counter);
    expect(counters).not.toContainEqual(expect.objectContaining({ min: 5, max: 1 }));
  });
});
