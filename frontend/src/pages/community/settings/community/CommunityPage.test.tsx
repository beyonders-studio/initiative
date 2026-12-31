import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { expect, it } from "vitest";

import { buildCommunity } from "@/__tests__/factories";
import { renderPage } from "@/__tests__/helpers/render";
import { CommunityContext, useCommunities } from "@/hooks/useCommunities";

import { CommunityPage } from "./CommunityPage";

const community = buildCommunity({ id: 1, name: "Bakers", role: "admin" });

/** The page, beside a button that saves other units, as its own row does. */
const Page = () => {
  const context = useCommunities();
  const [active, setActive] = useState(community);
  return (
    <CommunityContext value={{ ...context, communities: [active], activeCommunity: active }}>
      <button type="button" onClick={() => setActive({ ...active, units: "metric" })}>
        Save units
      </button>
      <CommunityPage />
    </CommunityContext>
  );
};

it("keeps a name being typed when another setting saves", async () => {
  renderPage(Page);
  const name = await screen.findByDisplayValue("Bakers");
  await userEvent.type(name, " united");
  await userEvent.click(screen.getByRole("button", { name: "Save units" }));

  await waitFor(() =>
    expect(screen.getByRole("combobox", { name: "Units" })).toHaveTextContent("Metric")
  );
  expect(name).toHaveValue("Bakers united");
});
