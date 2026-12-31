import { waitFor } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";

import { buildCommunity, buildUser } from "@/__tests__/factories";
import { renderPage } from "@/__tests__/helpers/render";
import { getClock, setClock } from "@/ui/host";

import { useClockSync } from "./useClockSync";

const Probe = () => {
  useClockSync();
  return null;
};

afterEach(() => setClock({ metric: false }));

it.each([
  ["metric", false, "/c/7/files", true],
  ["imperial", true, "/c/7/files", false],
  ["auto", true, "/c/7/files", true],
  // Outside the community, the reader's own preference stands.
  ["imperial", true, "/my/tasks", true],
] as const)(
  "measures by a community on %s, own metric %s, at %s",
  async (units, own, path, metric) => {
    setClock({ metric: !metric });
    const community = buildCommunity({ id: 7, units });
    renderPage(Probe, {
      auth: { user: buildUser({ metric_units: own }) },
      communities: { communities: [community], activeCommunity: community, activeCommunityId: 7 },
      initialRoute: path,
    });
    await waitFor(() => expect(getClock().metric).toBe(metric));
  }
);
