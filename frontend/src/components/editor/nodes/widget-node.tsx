/**
 * A dashboard widget in a document's words.
 *
 * The node holds the widget as a dashboard stores it, without the dashboard's
 * grid place (`PlacedWidget`): its type, its binding, its title, its options.
 * What it shows is read from what the document saves, by its id, as a
 * dashboard's widgets are read from what the dashboard saves
 * (`/widget-data/{reference}`), so a reader only ever replays what an editor
 * saved. Its `text` is its title, which is what an export, the search index and
 * a copied selection read. Its `rows` are how tall an editor made it, in a
 * dashboard's grid rows; without them it is as tall as on a dashboard, or as
 * what it holds for a long read.
 *
 * Drawn by a lazily loaded block, so neither the editor's chunk nor the
 * server's editor carries the widget runtime until a page holds one.
 */

import { $dfsIterator } from "@lexical/utils";
import {
  DecoratorNode,
  type DOMConversionMap,
  type DOMConversionOutput,
  type DOMExportOutput,
  type LexicalNode,
  type NodeKey,
  type SerializedLexicalNode,
  type Spread,
} from "lexical";
import { type JSX, lazy, Suspense } from "react";

import { newPlacedWidgetId, type PlacedWidget } from "@/lib/widgets/definition";
import { Skeleton } from "@/ui/skeleton";

export type SerializedWidgetNode = Spread<
  {
    widget: PlacedWidget;
    /** Its title, for whatever reads the page as text. */
    text: string;
    rows?: number;
  },
  SerializedLexicalNode
>;

const WIDGET_ATTR = "data-lexical-widget";
const ROWS_ATTR = "data-lexical-widget-rows";

const WidgetBlock = lazy(() => import("@/components/editor/nodes/widget-block"));

function $convertWidgetElement(domNode: HTMLElement): DOMConversionOutput | null {
  try {
    const widget = JSON.parse(domNode.getAttribute(WIDGET_ATTR) ?? "") as PlacedWidget;
    const rows = Number(domNode.getAttribute(ROWS_ATTR)) || undefined;
    return typeof widget?.type === "string" ? { node: $createWidgetNode(widget, rows) } : null;
  } catch {
    return null;
  }
}

export class WidgetNode extends DecoratorNode<JSX.Element> {
  __widget: PlacedWidget;
  __rows: number | undefined;

  static getType(): string {
    return "widget";
  }

  static clone(node: WidgetNode): WidgetNode {
    return new WidgetNode(node.__widget, node.__rows, node.__key);
  }

  static importJSON(serialized: SerializedWidgetNode): WidgetNode {
    return new WidgetNode(serialized.widget, serialized.rows);
  }

  constructor(widget: PlacedWidget, rows?: number, key?: NodeKey) {
    super(key);
    this.__widget = widget;
    this.__rows = rows;
  }

  exportJSON(): SerializedWidgetNode {
    return {
      ...super.exportJSON(),
      widget: this.__widget,
      text: this.getTextContent(),
      ...(this.__rows ? { rows: this.__rows } : {}),
      type: "widget",
      version: 1,
    };
  }

  getWidget(): PlacedWidget {
    return this.getLatest().__widget;
  }

  setWidget(widget: PlacedWidget): this {
    const writable = this.getWritable();
    writable.__widget = widget;
    return writable;
  }

  /** Make it `rows` grid rows tall, or as tall as it is anywhere else. */
  setRows(rows: number | undefined): this {
    const writable = this.getWritable();
    writable.__rows = rows;
    return writable;
  }

  getTextContent(): string {
    return this.getLatest().__widget.title ?? "";
  }

  createDOM(): HTMLElement {
    return document.createElement("div");
  }

  updateDOM(): false {
    return false;
  }

  exportDOM(): DOMExportOutput {
    const element = document.createElement("div");
    element.setAttribute(WIDGET_ATTR, JSON.stringify(this.__widget));
    if (this.__rows) element.setAttribute(ROWS_ATTR, String(this.__rows));
    element.textContent = this.getTextContent();
    return { element };
  }

  /** Reads back what `exportDOM` wrote, so a copied widget pastes live. */
  static importDOM(): DOMConversionMap | null {
    return {
      div: (domNode: HTMLElement) =>
        domNode.hasAttribute(WIDGET_ATTR)
          ? { conversion: $convertWidgetElement, priority: 2 }
          : null,
    };
  }

  isInline(): false {
    return false;
  }

  isKeyboardSelectable(): true {
    return true;
  }

  decorate(): JSX.Element {
    return (
      <Suspense fallback={<Skeleton className="h-56 w-full" />}>
        <WidgetBlock widget={this.__widget} rows={this.__rows} nodeKey={this.getKey()} />
      </Suspense>
    );
  }
}

export function $createWidgetNode(widget: PlacedWidget, rows?: number): WidgetNode {
  return new WidgetNode(widget, rows);
}

export function $isWidgetNode(node: LexicalNode | null | undefined): node is WidgetNode {
  return node instanceof WidgetNode;
}

/**
 * A copy pasted into the same body takes an id of its own: its id names what
 * it reads from the body's saved widgets, so no two may share one.
 */
export function $keepWidgetIdOwn(node: WidgetNode): void {
  const { id } = node.getWidget();
  for (const { node: other } of $dfsIterator()) {
    if ($isWidgetNode(other) && !other.is(node) && other.getWidget().id === id) {
      node.setWidget({ ...node.getWidget(), id: newPlacedWidgetId() });
      return;
    }
  }
}
