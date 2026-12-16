import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";

import { EmailAddressField } from "./EmailAddressField";

const serve = (mailName: string | null) => {
  const saved: unknown[] = [];
  server.use(
    communityHttp.get("/email", () =>
      HttpResponse.json({ domain: "in.example.com", enabled: true, mail_name: mailName })
    ),
    communityHttp.get("/email/addresses", () =>
      HttpResponse.json({
        items: [{ name: "orders", project_id: 4, calendar_id: null, install_id: null }],
      })
    ),
    communityHttp.put("/email/addresses", async ({ request }) => {
      saved.push(await request.json());
      return new HttpResponse(null, { status: 204 });
    })
  );
  return saved;
};

describe("EmailAddressField", () => {
  it("shows a project's address under the mail name and saves a new one", async () => {
    const saved = serve("acme");
    renderWithProviders(
      <EmailAddressField target={{ kind: "project_id", id: 4 }} canEdit={true} />
    );

    const input = await screen.findByDisplayValue("orders");
    expect(screen.getByText("@acme.in.example.com")).toBeInTheDocument();
    await userEvent.clear(input);
    await userEvent.type(input, "Invoices");
    await userEvent.click(screen.getByRole("button", { name: "Save address" }));

    await waitFor(() => expect(saved).toEqual([{ name: "invoices", project_id: 4 }]));
  });

  it("waits for the community's mail name", async () => {
    serve(null);
    renderWithProviders(
      <EmailAddressField target={{ kind: "calendar_id", id: 2 }} canEdit={true} />
    );

    expect(await screen.findByText(/needs a mail name/)).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });
});
