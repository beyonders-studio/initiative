import { screen } from "@testing-library/react";
import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { buildForm, buildFormResponse } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import type { FormResponseRead } from "@/api/generated/initiativeAPI.schemas";

import { FormOnItem } from "./FormPart";

/** A task's page part asking form 7, whose responses about the task are
 *  `responses`. Answers the searches the part made. */
const show = (responses: FormResponseRead[], required = true) => {
  const asked: URLSearchParams[] = [];
  server.use(
    communityHttp.get("/forms/:formId", () =>
      HttpResponse.json(buildForm({ id: 7, name: "Release checklist" }))
    ),
    communityHttp.get("/forms/:formId/responses", ({ request }) => {
      asked.push(new URL(request.url).searchParams);
      return HttpResponse.json({
        items: responses,
        total_count: responses.length,
        page: 1,
        page_size: 50,
        has_next: false,
        has_prev: false,
      });
    })
  );
  renderPage(() => (
    <FormOnItem formId={7} required={required} subject={{ kind: "task", id: 12 }} />
  ));
  return asked;
};

describe("FormOnItem", () => {
  it("shows a required form with no response about the item as missing", async () => {
    const asked = show([]);

    expect(await screen.findByRole("link", { name: "Release checklist" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Fill in" })).toBeInTheDocument();
    expect(await screen.findByText("Required, and not filled in yet.")).toBeInTheDocument();
    // The responses read are the item's own.
    expect(asked[0]?.get("subject_kind")).toBe("task");
    expect(asked[0]?.get("subject_id")).toBe("12");
  });

  it("is answered by a response about the item that counts", async () => {
    show([buildFormResponse({ id: 30, form_id: 7, subject: { kind: "task", id: 12 } })]);

    expect(await screen.findByText("Submitted")).toBeInTheDocument();
    expect(screen.queryByText("Required, and not filled in yet.")).not.toBeInTheDocument();
  });

  it("is still missing while the item's only response no longer counts", async () => {
    show([buildFormResponse({ id: 31, form_id: 7, counts: false })]);

    expect(await screen.findByText("No longer counts")).toBeInTheDocument();
    expect(screen.getByText("Required, and not filled in yet.")).toBeInTheDocument();
  });
});
