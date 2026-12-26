import type { TagRead, TagSummary } from "@/api/generated/initiativeAPI.schemas";

let counter = 0;

export function resetCounter(): void {
  counter = 0;
}

const TAG_COLORS = [
  "#ef4444",
  "#f97316",
  "#eab308",
  "#22c55e",
  "#3b82f6",
  "#8b5cf6",
  "#ec4899",
  "#6b7280",
];

export function buildTagSummary(overrides: Partial<TagSummary> = {}): TagSummary {
  counter++;
  return {
    id: counter,
    name: `Tag ${counter}`,
    color: TAG_COLORS[(counter - 1) % TAG_COLORS.length],
    initiative_id: null,
    type: null,
    options: null,
    currency: null,
    counter: null,
    value: null,
    ...overrides,
  };
}

export function buildTag(overrides: Partial<TagRead> = {}): TagRead {
  counter++;
  return {
    id: counter,
    name: `Tag ${counter}`,
    color: TAG_COLORS[(counter - 1) % TAG_COLORS.length],
    community_id: 1,
    initiative_id: null,
    type: null,
    position: 0,
    options: null,
    currency: null,
    counter: null,
    uses: 0,
    created_at: "2026-01-15T00:00:00.000Z",
    updated_at: "2026-01-15T00:00:00.000Z",
    ...overrides,
  };
}
