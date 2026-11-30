import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import {
  buildCommunity,
  buildForm,
  buildFormQuestion,
  buildFormResponse,
  buildFormSection,
  buildFormVersion,
} from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import { type FormResponseWrite, MetadataType } from "@/api/generated/initiativeAPI.schemas";

import { EntryFormGate } from "./EntryFormGate";

/** A community whose entry form the reader owes until they submit it. */
const owing = () => {
  const answered: FormResponseWrite[] = [];
  const question = buildFormQuestion({
    required: true,
    definition: { id: 501, name: "How did you find us?", type: MetadataType.text },
  });
  server.use(
    communityHttp.get("/entry-form/", () =>
      HttpResponse.json({
        form_id: 5,
        window_hours: 24,
        set_at: "2026-11-01T00:00:00Z",
        owed: answered.length === 0 ? { form_id: 5, due_at: "2026-11-30T12:00:00.000Z" } : null,
      })
    ),
    communityHttp.get("/forms/:formId", () =>
      HttpResponse.json(
        buildForm({ id: 5, name: "House rules", initiative_id: null, current_version_id: 50 })
      )
    ),
    communityHttp.get("/forms/:formId/versions/:versionId", () =>
      HttpResponse.json(
        buildFormVersion({
          id: 50,
          form_id: 5,
          sections: [buildFormSection({ questions: [question] })],
        })
      )
    ),
    communityHttp.post("/forms/:formId/responses", async ({ request }) => {
      answered.push((await request.json()) as FormResponseWrite);
      return HttpResponse.json(buildFormResponse({ form_id: 5, form_version_id: 50 }), {
        status: 201,
      });
    })
  );
  renderPage(() => <EntryFormGate community={buildCommunity({ id: 1, name: "Harbour" })} />);
  return answered;
};

describe("EntryFormGate", () => {
  it("asks a newcomer the entry form before anything else, until they submit it", async () => {
    const user = userEvent.setup();
    const answered = owing();

    const dialog = await screen.findByRole("dialog", { name: "House rules" });
    expect(within(dialog).getByText(/^Answer by /)).toBeInTheDocument();
    // Answering or leaving are the only ways out.
    expect(within(dialog).queryByRole("button", { name: "Close" })).not.toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Leave the community" })).toBeEnabled();
    await user.keyboard("{Escape}");
    expect(screen.getByRole("dialog", { name: "House rules" })).toBeInTheDocument();

    await user.type(
      await within(dialog).findByRole("textbox", { name: "How did you find us?" }),
      "A friend"
    );
    await user.click(within(dialog).getByRole("button", { name: "Submit" }));

    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "House rules" })).not.toBeInTheDocument()
    );
    // Answered on its own, about nobody else.
    expect(answered).toEqual([
      { answers: [{ property_id: 501, value: "A friend" }], removed: [], submit: true },
    ]);
  });
});
