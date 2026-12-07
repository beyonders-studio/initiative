import { cn } from "@/ui/lib/utils";

import { readCell, renderCell } from "./format";
import type { SceneNode } from "./sceneSpec";
import { toneTextClass } from "./tone";

type Node = Extract<SceneNode, { kind: "table" }>;

/**
 * A read-only grid. No row actions, no inline editing, no selection — a
 * dashboard shows what is there and working with it is a project view's job.
 */
export function TableNode({ node }: { node: Node }) {
  const record = node.columns.some((column) => column.header);
  return (
    <div className="h-full w-full overflow-auto">
      <table className="w-full border-collapse text-sm">
        {node.columns.some((column) => column.label !== "") && (
          <thead className="sticky top-0 bg-card">
            <tr className="border-border border-b">
              {node.columns.map((column) => (
                <th
                  key={column.key}
                  scope="col"
                  className={cn(
                    "px-2 py-1.5 font-medium text-muted-foreground text-xs",
                    column.align === "end" ? "text-right" : "text-left"
                  )}
                >
                  {column.label ?? column.key}
                </th>
              ))}
            </tr>
          </thead>
        )}
        <tbody>
          {node.rows.map((row, index) => (
            <tr key={index} className="border-border/50 border-b last:border-0">
              {node.columns.map((column) => {
                const cell = readCell(row[column.key] ?? null);
                const Cell = column.header ? "th" : "td";
                return (
                  <Cell
                    key={column.key}
                    scope={column.header ? "row" : undefined}
                    className={cn(
                      "px-2 py-1.5",
                      record ? "break-words align-top" : "max-w-[16rem] truncate",
                      // A record's names take the room they need and no more,
                      // so each value sits beside its name.
                      column.header && "w-px whitespace-nowrap font-semibold",
                      column.align === "end" ? "text-right tabular-nums" : "text-left",
                      // A toned cell wears a text token, never the raw color —
                      // a light categorical hue is illegible as text.
                      cell.tone && toneTextClass(cell.tone)
                    )}
                  >
                    {renderCell(cell.value, cell.format ?? column.format)}
                  </Cell>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
