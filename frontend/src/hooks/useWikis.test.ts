import { describe, expect, it } from "vitest";

import { buildWikiPage } from "@/__tests__/factories";
import { WikiPageKind, type WikiPageSummary } from "@/api/generated/initiativeAPI.schemas";

import { movedRow } from "./useWikis";

describe("a row moved while the move is in flight", () => {
  const opened = buildWikiPage({ id: 1 });
  const inside = buildWikiPage({ id: 2, parent_page_id: 1 });
  const other = buildWikiPage({ id: 3 });
  const file = buildWikiPage({ id: 2, kind: WikiPageKind.file });
  const rows = [opened, inside, other, file];
  const shape = (moved: WikiPageSummary[]) =>
    moved.map((row) => `${row.kind}:${row.id}<${row.parent_page_id}`);

  it("files it at its place among what is already filed there", () => {
    expect(shape(movedRow(rows, WikiPageKind.page, 3, { parent_page_id: 1, position: 0 }))).toEqual(
      ["page:1<null", "page:3<1", "page:2<1", "file:2<null"]
    );
    expect(shape(movedRow(rows, WikiPageKind.file, 2, { parent_page_id: 1, position: 1 }))).toEqual(
      ["page:1<null", "page:2<1", "page:3<null", "file:2<1"]
    );
  });
});
