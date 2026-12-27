import { screen } from "@testing-library/react";
import { expect, it } from "vitest";

import { buildCommunity } from "@/__tests__/factories";
import { renderWithProviders } from "@/__tests__/helpers/render";
import { useCommunities } from "@/hooks/useCommunities";

import { InCommunity } from "./InCommunity";

const Shown = () => {
  const { activeCommunity, activeCommunityReadOnly } = useCommunities();
  return <p>{`${activeCommunity?.name}: ${activeCommunityReadOnly ? "read" : "write"}`}</p>;
};

it("acts in the community it names, by what the reader may do there", () => {
  const open = buildCommunity({ id: 1, name: "Open" });
  const frozen = buildCommunity({ id: 2, name: "Frozen", content_read_only: true });
  renderWithProviders(
    <InCommunity communityId={2}>
      <Shown />
    </InCommunity>,
    { communities: { communities: [open, frozen], activeCommunityId: 1, activeCommunity: open } }
  );
  expect(screen.getByText("Frozen: read")).toBeInTheDocument();
});
