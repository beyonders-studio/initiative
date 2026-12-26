import { describe, expect, it } from "vitest";

import { MetadataType, type TagSummary } from "@/api/generated/initiativeAPI.schemas";
import { tagsIn } from "@/lib/tags";

const tag = (id: number, type: MetadataType | null, value: unknown): TagSummary => ({
  id,
  name: `Tag ${id}`,
  color: "#000000",
  initiative_id: null,
  type,
  options: null,
  currency: null,
  counter: null,
  value,
});

describe("tagsIn", () => {
  it("sends a person or file by id, and a signature only as typed or cleared", () => {
    const signed = { user: { id: 7 }, name: "Ada", signed_at: "2026-12-01T00:00:00Z" };
    expect(
      tagsIn([
        tag(1, null, true),
        tag(2, MetadataType.user_reference, { id: 7, display_name: "Ada" }),
        tag(3, MetadataType.file, { id: 9, name: "Plan.pdf" }),
        tag(4, MetadataType.signature, signed),
        tag(5, MetadataType.signature, "Grace"),
        tag(6, MetadataType.signature, null),
      ])
    ).toEqual([
      { tag_id: 1 },
      { tag_id: 2, value: 7 },
      { tag_id: 3, value: 9 },
      { tag_id: 5, value: "Grace" },
      { tag_id: 6, value: null },
    ]);
  });
});
