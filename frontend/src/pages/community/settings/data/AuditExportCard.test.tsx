import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { buildCommunity } from "@/__tests__/factories";
import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";

import { AuditExportCard } from "./AuditExportCard";

const URL = "*/api/v1/communities/1/audit-export";
const activeCommunity = buildCommunity({ id: 1, role: "superadmin" });
const render = () =>
  renderWithProviders(<AuditExportCard />, {
    communities: { communities: [activeCommunity], activeCommunityId: 1, activeCommunity },
  });
const state = (o: Record<string, unknown> = {}) =>
  http.get(URL, () => HttpResponse.json({ offered: true, included: true, latest: null, ...o }));
const latest = (status: string) => ({
  id: "0b0f5c1e-0000-4000-8000-000000000000",
  requested_by_id: 1,
  starts_at: "2026-11-01T00:00:00Z",
  ends_at: "2026-12-01T00:00:00Z",
  format: "csv",
  status,
  created_at: "2026-12-01T00:00:00Z",
});

describe("AuditExportCard", () => {
  it("asks for a range that ends after it starts", async () => {
    let sent: { starts_at: string; ends_at: string; format: string } | undefined;
    server.use(
      state(),
      http.post(URL, async ({ request }) => {
        sent = (await request.json()) as typeof sent;
        return HttpResponse.json(latest("pending"), { status: 201 });
      })
    );
    render();

    await userEvent.click(await screen.findByRole("button", { name: "Export" }));

    await waitFor(() => expect(sent?.format).toBe("csv"));
    expect(Date.parse(sent?.starts_at ?? "")).toBeLessThan(Date.parse(sent?.ends_at ?? ""));
  });

  it("offers nothing more while one is being made", async () => {
    server.use(state({ latest: latest("running") }));
    render();

    expect(await screen.findByText("Running")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export" })).toBeDisabled();
  });

  it("says why an export was not made", async () => {
    server.use(state({ latest: latest("refused") }));
    render();

    expect(await screen.findByText(/at least 3 days/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export" })).toBeEnabled();
  });

  it("says when the plan does not include it", async () => {
    server.use(state({ included: false }));
    render();

    expect(await screen.findByText(/plan doesn't include/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Export" })).not.toBeInTheDocument();
  });

  it("shows nothing on a server that does not run the exporter", async () => {
    let asked = false;
    server.use(
      http.get(URL, () => {
        asked = true;
        return HttpResponse.json({ offered: false, included: true, latest: null });
      })
    );
    render();

    await waitFor(() => expect(asked).toBe(true));
    expect(screen.queryByText("Export the audit log")).not.toBeInTheDocument();
  });
});
