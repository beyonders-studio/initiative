import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { buildDataJob } from "@/__tests__/factories";
import { renderWithProviders } from "@/__tests__/helpers/render";

import { ImportReport } from "./ImportReport";

describe("ImportReport", () => {
  it("says where each plug-in's own part of a restore stands", async () => {
    renderWithProviders(
      <ImportReport
        job={buildDataJob({
          direction: "import",
          source: "backup",
          status: "done",
          result: { per_tool: {} },
          plugin_parts: [
            { listing_uid: "HARD0000000000", name: "Hoard", state: "pending" },
            { listing_uid: "LEDGER00000000", name: "Ledger", state: "done" },
            { listing_uid: "VAVLT000000000", name: "Vault", state: "failed" },
          ],
        })}
      />
    );

    expect(await screen.findByText("What each plug-in keeps of its own:")).toBeInTheDocument();
    expect(screen.getByText("Hoard — waiting for the plug-in")).toBeInTheDocument();
    expect(screen.getByText("Ledger — restored by the plug-in")).toBeInTheDocument();
    expect(screen.getByText("Vault — failed")).toBeInTheDocument();
  });

  it("says nothing of plug-in parts when the restore had none", async () => {
    renderWithProviders(
      <ImportReport
        job={buildDataJob({
          direction: "import",
          source: "backup",
          status: "done",
          result: {
            initiatives: [{ source_id: 1, initiative_id: 2, name: "Lore" }],
            per_tool: {},
          },
        })}
      />
    );

    expect(await screen.findByText(/1 initiative created/)).toBeInTheDocument();
    expect(screen.queryByText("What each plug-in keeps of its own:")).not.toBeInTheDocument();
  });
});
