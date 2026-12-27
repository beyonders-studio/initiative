import type {
  EditorConfig,
  LexicalEditor,
  LexicalNode,
  NodeKey,
  SerializedEditor,
  SerializedLexicalNode,
  Spread,
} from "lexical";
import { $applyNodeReplacement, createEditor, DecoratorNode } from "lexical";
import * as React from "react";
import { type JSX, Suspense } from "react";

import { $getFormat, $setFormat, drawPlace } from "@/ui/editor/nodes/format-state";

const ShapeComponent = React.lazy(() => import("@/ui/editor/editor-ui/shape-component"));

/** A shape put in with a click is an inch square. */
const SIZE = 96;

// What a stored shape holds, as anybody who could write it stored it.
const sizeOf = (value: unknown) => (typeof value === "number" && value > 0 ? value : SIZE);
const textOf = (value: unknown) => (typeof value === "string" ? value : "");

export interface ShapePayload {
  /** The DrawingML preset it draws (`ui/preset-shapes.ts`). */
  shape: string;
  /** Kept colors, as the color picker keeps them; empty for none. */
  fill: string;
  outline?: string;
  width?: number;
  height?: number;
}

export type SerializedShapeNode = Spread<
  {
    shape: string;
    width: number;
    height: number;
    fill: string;
    /** The text inside it: its own editor's state, as a picture keeps its
     *  caption. */
    textBody: SerializedEditor;
  },
  SerializedLexicalNode
>;

/** A shape drawn in the text: a preset at a size, filled, with text inside
 *  it; its outline and the rest of its format are node state
 *  (`format-state.ts`). */
export class ShapeNode extends DecoratorNode<JSX.Element> {
  __shape: string;
  __width: number;
  __height: number;
  __fill: string;
  /** The text's editor, which shows `__textBodyState`. */
  __textBody: LexicalEditor;
  /** The text, as its editor's state in JSON; empty for none written. A
   *  nested editor is not a value collaboration can carry, so this is what
   *  syncs and saves. */
  __textBodyState: string;

  static getType(): string {
    return "shape";
  }

  static clone(node: ShapeNode): ShapeNode {
    return new ShapeNode(
      node.__shape,
      node.__width,
      node.__height,
      node.__fill,
      node.__textBody,
      node.__textBodyState,
      node.__key
    );
  }

  static importJSON(serialized: SerializedShapeNode): ShapeNode {
    const { shape, width, height, fill, textBody } = serialized;
    const node = $createShapeNode({
      shape: textOf(shape),
      width: sizeOf(width),
      height: sizeOf(height),
      fill: textOf(fill),
    }).updateFromJSON(serialized);
    if (textBody?.editorState) node.__textBodyState = JSON.stringify(textBody.editorState);
    return node;
  }

  exportJSON(): SerializedShapeNode {
    return {
      ...super.exportJSON(),
      shape: this.__shape,
      width: this.__width,
      height: this.__height,
      fill: this.__fill,
      textBody: this.__textBodyState
        ? { editorState: JSON.parse(this.__textBodyState) }
        : this.__textBody.toJSON(),
      type: "shape",
      version: 1,
    };
  }

  constructor(
    shape: string,
    width: number,
    height: number,
    fill: string,
    textBody?: LexicalEditor,
    textBodyState?: string,
    key?: NodeKey
  ) {
    super(key);
    this.__shape = shape;
    this.__width = width;
    this.__height = height;
    this.__fill = fill;
    this.__textBody = textBody ?? createEditor({ nodes: [] });
    this.__textBodyState = textBodyState ?? "";
  }

  setSize(width: number, height: number): void {
    const writable = this.getWritable();
    writable.__width = width;
    writable.__height = height;
  }

  /** Another preset, its form as that preset first draws it. */
  setShape(shape: string): void {
    const writable = this.getWritable();
    writable.__shape = shape;
    $setFormat(writable, { adjustments: {} });
  }

  setFill(fill: string): void {
    this.getWritable().__fill = fill;
  }

  getTextBodyState(): string {
    return this.getLatest().__textBodyState;
  }

  setTextBodyState(textBodyState: string): void {
    this.getWritable().__textBodyState = textBodyState;
  }

  createDOM(config: EditorConfig): HTMLElement {
    const span = document.createElement("span");
    const className = config.theme.shape;
    if (typeof className === "string") span.className = className;
    this.updateDOM(this, span);
    return span;
  }

  /** Where it is among the text and the layers is drawn on its own element. */
  updateDOM(_prevNode: unknown, dom: HTMLElement): false {
    drawPlace(dom, $getFormat(this, "direct"), this.__width);
    return false;
  }

  decorate(): JSX.Element {
    return (
      <Suspense fallback={null}>
        <ShapeComponent
          nodeKey={this.getKey()}
          shape={this.__shape}
          width={this.__width}
          height={this.__height}
          fill={this.__fill}
          format={$getFormat(this, "direct")}
          textBody={this.__textBody}
          textBodyState={this.__textBodyState}
        />
      </Suspense>
    );
  }
}

export function $createShapeNode({
  shape,
  fill,
  outline,
  width = SIZE,
  height = SIZE,
}: ShapePayload): ShapeNode {
  const node = $applyNodeReplacement(new ShapeNode(shape, width, height, fill));
  if (outline) $setFormat(node, { outline });
  return node;
}

export function $isShapeNode(node: LexicalNode | null | undefined): node is ShapeNode {
  return node instanceof ShapeNode;
}
