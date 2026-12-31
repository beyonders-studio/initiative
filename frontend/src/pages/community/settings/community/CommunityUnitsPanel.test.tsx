import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { expect, it, vi } from "vitest";

import { buildCommunity } from "@/__tests__/factories";
import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";

import { CommunityUnitsPanel } from "./CommunityUnitsPanel";

it("starts on Auto and saves the units picked for the community", async () => {
  const saved: unknown[] = [];
  const community = buildCommunity({ id: 1 });
  const updateCommunityInState = vi.fn();
  server.use(
    http.patch("*/api/v1/communities/1", async ({ request }) => {
      saved.push(await request.json());
      return HttpResponse.json({ ...community, units: "metric" });
    })
  );
  renderWithProviders(<CommunityUnitsPanel community={community} />, {
    communities: { updateCommunityInState },
  });

  const select = await screen.findByRole("combobox", { name: "Units" });
  expect(select).toHaveTextContent("Auto");
  await userEvent.click(select);
  await userEvent.click(await screen.findByRole("option", { name: /^Metric/ }));

  await waitFor(() => expect(saved).toEqual([{ units: "metric" }]));
  await waitFor(() =>
    expect(updateCommunityInState).toHaveBeenCalledWith(
      expect.objectContaining({ units: "metric" })
    )
  );
});
