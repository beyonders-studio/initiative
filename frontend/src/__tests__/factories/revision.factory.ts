import type { RevisionRead } from "@/api/generated/initiativeAPI.schemas";

let counter = 0;

export function resetCounter(): void {
  counter = 0;
}

/** One revision of a task: by default, user 1 changing its title a minute
 *  after the one before. Pass `occurred_at` to place it in time, and
 *  `source` with `source_row` for a row filed on it. */
export function buildRevision(overrides: Partial<RevisionRead> = {}): RevisionRead {
  counter++;
  return {
    id: counter,
    occurred_at: new Date(Date.UTC(2026, 10, 1, 9, counter)).toISOString(),
    editors: [1],
    install_id: null,
    source: "tasks",
    source_id: 7,
    action: "updated",
    changes: { title: [`Title ${counter - 1}`, `Title ${counter}`] },
    source_row: null,
    name: null,
    ...overrides,
  };
}
