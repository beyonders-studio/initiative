/**
 * The trusted renderer.
 *
 * This is the only code that turns widget output into DOM, and it accepts
 * exactly one input shape: a `SceneNode` that has already been through
 * `validateScene`. Everything it draws is a value mapped onto a prop — no node
 * carries markup, a URL, or a handler, so there is nothing here that could
 * execute what a widget sent. Strings arrive as React children and are escaped
 * on the way out.
 *
 * The dispatch below is deliberately total: every node kind in the vocabulary
 * has a component, and the default arm renders nothing rather than guessing.
 */

import { lazy, memo, Suspense } from "react";

import { host } from "@/ui/host";
import { cn } from "@/ui/lib/utils";

import { BoardNode, ListNode } from "./BoardNode";
import { FactsNode } from "./FactsNode";
import { FunnelNode } from "./FunnelNode";
import { MatrixNode } from "./MatrixNode";
import { MetricNode } from "./MetricNode";
import { ProgressNode } from "./ProgressNode";
import { SeriesNode } from "./SeriesNode";
import type { SceneNode } from "./sceneSpec";
import { TableNode } from "./TableNode";
import { TimelineNode } from "./TimelineNode";
import { toneTextClass } from "./tone";

export interface SceneNodeProps<T extends SceneNode = SceneNode> {
  node: T;
}

const GAP_CLASSES = { none: "gap-0", sm: "gap-2", md: "gap-4" } as const;

function StackNode({ node }: SceneNodeProps<Extract<SceneNode, { kind: "stack" }>>) {
  return (
    <div
      className={cn(
        "flex h-full w-full min-w-0",
        node.direction === "row" ? "flex-row" : "flex-col",
        GAP_CLASSES[node.gap ?? "md"],
        node.scroll && "overflow-auto"
      )}
    >
      {node.children.map((child, index) => (
        <div
          key={index}
          className={cn("min-w-0", node.scroll ? "shrink-0" : "min-h-0")}
          style={node.scroll ? undefined : { flex: node.weights?.[index] ?? 1 }}
        >
          <SceneRenderer node={child} />
        </div>
      ))}
    </div>
  );
}

const TEXT_CLASSES = {
  heading: "font-semibold text-lg",
  body: "text-sm",
  caption: "text-muted-foreground text-xs",
} as const;

const RichNode = lazy(() => import("./RichNode"));

function TextNode({ node }: SceneNodeProps<Extract<SceneNode, { kind: "text" }>>) {
  const path = node.open && host.itemPath?.(node.open);
  return (
    <p className={cn(TEXT_CLASSES[node.variant ?? "body"], toneTextClass(node.tone))}>
      {path ? (
        <host.Link to={path} hash={node.open?.anchor} className="hover:underline">
          {node.text}
        </host.Link>
      ) : (
        node.text
      )}
    </p>
  );
}

function ImageNode({ node }: SceneNodeProps<Extract<SceneNode, { kind: "image" }>>) {
  return host.ItemPicture ? (
    <Suspense fallback={null}>
      <host.ItemPicture item={node.item} />
    </Suspense>
  ) : null;
}

function EmptyNode({ node }: SceneNodeProps<Extract<SceneNode, { kind: "empty" }>>) {
  return (
    <div className="flex h-full w-full items-center justify-center p-4 text-center">
      <p className="text-muted-foreground text-sm">{node.message}</p>
    </div>
  );
}

export const SceneRenderer = memo(function SceneRenderer({ node }: SceneNodeProps) {
  switch (node.kind) {
    case "metric":
      return <MetricNode node={node} />;
    case "series":
      return <SeriesNode node={node} />;
    case "timeline":
      return <TimelineNode node={node} />;
    case "funnel":
      return <FunnelNode node={node} />;
    case "progress":
      return <ProgressNode node={node} />;
    case "matrix":
      return <MatrixNode node={node} />;
    case "table":
      return <TableNode node={node} />;
    case "board":
      return <BoardNode node={node} />;
    case "list":
      return <ListNode node={node} />;
    case "facts":
      return <FactsNode node={node} />;
    case "text":
      return <TextNode node={node} />;
    case "rich":
      return (
        <Suspense fallback={null}>
          <RichNode node={node} />
        </Suspense>
      );
    case "image":
      return <ImageNode node={node} />;
    case "empty":
      return <EmptyNode node={node} />;
    case "stack":
      return <StackNode node={node} />;
    default:
      return null;
  }
});
