import { screen } from "@testing-library/react";
import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { buildFolder } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import { Tool } from "@/api/generated/initiativeAPI.schemas";

import { ItemFolder } from "./ItemFolder";

describe("ItemFolder", () => {
  it("links the path to the folder a thing is in, and shows nothing for one in none", async () => {
    server.use(
      communityHttp.get("/folders", () =>
        HttpResponse.json({
          items: [
            buildFolder({ id: 1, name: "Invoices", parent_id: null }),
            buildFolder({ id: 2, name: "2026", parent_id: 1 }),
          ],
        })
      )
    );
    renderPage(() => (
      <>
        <ItemFolder tool={Tool.file} initiativeId={3} folderId={2} />
        <ItemFolder tool={Tool.file} initiativeId={3} folderId={null} />
      </>
    ));

    const link = await screen.findByRole("link", { name: /Invoices \/ 2026/ });
    expect(link).toHaveAttribute("href", expect.stringContaining("/i/3/folders/2"));
    expect(screen.getAllByRole("link")).toHaveLength(1);
  });
});
