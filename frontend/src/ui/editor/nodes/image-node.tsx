import type {
  DOMConversionMap,
  DOMConversionOutput,
  DOMExportOutput,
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

import { $getFormat, drawPlace } from "@/ui/editor/nodes/format-state";
import type { PhotoEdits } from "@/ui/photo-editor";

const ImageComponent = React.lazy(() => import("@/ui/editor/editor-ui/image-component"));

export interface ImagePayload {
  altText: string;
  caption?: LexicalEditor;
  height?: number;
  key?: NodeKey;
  maxWidth?: number;
  showCaption?: boolean;
  src: string;
  width?: number;
  captionsEnabled?: boolean;
  /** The picture `src` was edited from, kept to edit it again or put it back. */
  original?: string;
  /** The edits that made `src` from `original`. */
  edits?: PhotoEdits | null;
  /** The file in Files the picture was picked from, whose sharing decides who
   *  reads it. */
  fileId?: number;
}

function isGoogleDocCheckboxImg(img: HTMLImageElement): boolean {
  return (
    img.parentElement != null &&
    img.parentElement.tagName === "LI" &&
    img.previousSibling === null &&
    img.getAttribute("aria-roledescription") === "checkbox"
  );
}

function $convertImageElement(domNode: Node): null | DOMConversionOutput {
  const img = domNode as HTMLImageElement;
  if (img.src.startsWith("file:///") || isGoogleDocCheckboxImg(img)) {
    return null;
  }
  const { alt: altText, src, width, height } = img;
  const node = $createImageNode({ altText, height, src, width });
  return { node };
}

export type SerializedImageNode = Spread<
  {
    altText: string;
    caption: SerializedEditor;
    height?: number;
    maxWidth: number;
    showCaption: boolean;
    src: string;
    width?: number;
    original?: string;
    edits?: PhotoEdits | null;
    fileId?: number;
  },
  SerializedLexicalNode
>;

export class ImageNode extends DecoratorNode<JSX.Element> {
  __src: string;
  __altText: string;
  __width: "inherit" | number;
  __height: "inherit" | number;
  __maxWidth: number;
  __showCaption: boolean;
  __caption: LexicalEditor;
  /** The caption editor's state, as JSON; empty for one never written. The
   *  caption editor is the view, and this is the caption: a nested editor is
   *  not a value collaboration can carry, so this is what syncs and saves. */
  __captionState: string;
  // Captions cannot yet be used within editor cells
  __captionsEnabled: boolean;
  /** The picture it was edited from, kept to edit it again or put it back;
   *  empty when none is kept. Readers of the page can open it. */
  __original: string;
  /** The edits that made the picture from `__original`. */
  __edits: PhotoEdits | null;
  /** The file in Files the picture was picked from, which a reader it is
   *  refused to may ask for; null for one uploaded or pasted. */
  __fileId: number | null;

  static getType(): string {
    return "image";
  }

  static clone(node: ImageNode): ImageNode {
    return new ImageNode(
      node.__src,
      node.__altText,
      node.__maxWidth,
      node.__width,
      node.__height,
      node.__showCaption,
      node.__caption,
      node.__captionsEnabled,
      node.__captionState,
      node.__key
    );
  }

  afterCloneFrom(prevNode: this): void {
    super.afterCloneFrom(prevNode);
    this.__original = prevNode.__original;
    this.__edits = prevNode.__edits;
    this.__fileId = prevNode.__fileId;
  }

  static importJSON(serializedNode: SerializedImageNode): ImageNode {
    const { altText, height, width, maxWidth, caption, src, showCaption, original, edits, fileId } =
      serializedNode;
    // Its format is node state (`format-state.ts`), read by `updateFromJSON`.
    const node = $createImageNode({
      altText,
      height,
      maxWidth,
      showCaption,
      src,
      width,
      original: typeof original === "string" ? original : undefined,
      edits,
      fileId: typeof fileId === "number" ? fileId : undefined,
    }).updateFromJSON(serializedNode);
    // Handle legacy content that doesn't have caption
    if (caption?.editorState) {
      node.__captionState = JSON.stringify(caption.editorState);
      const nestedEditor = node.__caption;
      const editorState = nestedEditor.parseEditorState(caption.editorState);
      if (!editorState.isEmpty()) {
        nestedEditor.setEditorState(editorState);
      }
    }
    return node;
  }

  exportDOM(): DOMExportOutput {
    const element = document.createElement("img");
    element.setAttribute("src", this.__src);
    element.setAttribute("alt", this.__altText);
    element.setAttribute("width", this.__width.toString());
    element.setAttribute("height", this.__height.toString());
    return { element };
  }

  static importDOM(): DOMConversionMap | null {
    return {
      img: (node: Node) => ({
        conversion: $convertImageElement,
        priority: 0,
      }),
    };
  }

  constructor(
    src: string,
    altText: string,
    maxWidth: number,
    width?: "inherit" | number,
    height?: "inherit" | number,
    showCaption?: boolean,
    caption?: LexicalEditor,
    captionsEnabled?: boolean,
    captionState?: string,
    key?: NodeKey
  ) {
    super(key);
    this.__src = src;
    this.__altText = altText;
    this.__maxWidth = maxWidth;
    this.__width = width || "inherit";
    this.__height = height || "inherit";
    this.__showCaption = showCaption || false;
    this.__caption =
      caption ||
      createEditor({
        nodes: [],
      });
    this.__captionsEnabled = captionsEnabled || captionsEnabled === undefined;
    this.__captionState = captionState ?? "";
    this.__original = "";
    this.__edits = null;
    this.__fileId = null;
  }

  exportJSON(): SerializedImageNode {
    return {
      ...super.exportJSON(),
      altText: this.getAltText(),
      caption: this.__captionState
        ? { editorState: JSON.parse(this.__captionState) }
        : this.__caption.toJSON(),
      height: this.__height === "inherit" ? 0 : this.__height,
      maxWidth: this.__maxWidth,
      showCaption: this.__showCaption,
      src: this.getSrc(),
      type: "image",
      version: 1,
      width: this.__width === "inherit" ? 0 : this.__width,
      ...(this.__original ? { original: this.__original, edits: this.__edits } : {}),
      ...(this.__fileId !== null ? { fileId: this.__fileId } : {}),
    };
  }

  setWidthAndHeight(width: "inherit" | number, height: "inherit" | number): void {
    const writable = this.getWritable();
    writable.__width = width;
    writable.__height = height;
  }

  /** Draw the same picture from another address, as once its bytes are stored. */
  setSrc(src: string): void {
    this.getWritable().__src = src;
  }

  /** Show `src`, edited from `original` by `edits`; with no `original`,
   *  nothing is kept to edit it again from. A `ratio`, the new width over
   *  height, keeps its width and gives it their height. */
  setPicture(src: string, original: string, edits: PhotoEdits | null, ratio?: number | null): void {
    const writable = this.getWritable();
    writable.__src = src;
    writable.__original = original;
    writable.__edits = original ? edits : null;
    // Locked or not: a height kept from before would stretch the new picture.
    if (ratio && typeof writable.__width === "number") {
      writable.__height = Math.max(1, Math.round(writable.__width / ratio));
    }
  }

  setAltText(altText: string): void {
    this.getWritable().__altText = altText;
  }

  setShowCaption(showCaption: boolean): void {
    const writable = this.getWritable();
    writable.__showCaption = showCaption;
  }

  getCaptionState(): string {
    return this.getLatest().__captionState;
  }

  setCaptionState(captionState: string): void {
    const writable = this.getWritable();
    writable.__captionState = captionState;
  }

  // View

  createDOM(config: EditorConfig): HTMLElement {
    const span = document.createElement("span");
    const theme = config.theme;
    const className = theme.image;
    if (className !== undefined) {
      span.className = className;
    }
    this.updateDOM(this, span);
    return span;
  }

  /** Where it is among the text and the layers is drawn on its own element. */
  updateDOM(_prevNode: unknown, dom: HTMLElement): false {
    const width = typeof this.__width === "number" ? this.__width : 0;
    drawPlace(dom, $getFormat(this, "direct"), width);
    return false;
  }

  getSrc(): string {
    return this.__src;
  }

  getAltText(): string {
    return this.__altText;
  }

  decorate(): JSX.Element {
    return (
      <Suspense fallback={null}>
        <ImageComponent
          src={this.__src}
          original={this.__original}
          edits={this.__edits}
          fileId={this.__fileId}
          altText={this.__altText}
          width={this.__width}
          height={this.__height}
          format={$getFormat(this, "direct")}
          nodeKey={this.getKey()}
          showCaption={this.__showCaption}
          caption={this.__caption}
          captionState={this.__captionState}
          captionsEnabled={this.__captionsEnabled}
          resizable={true}
        />
      </Suspense>
    );
  }
}

export function $createImageNode({
  altText,
  height,
  maxWidth,
  captionsEnabled,
  src,
  width,
  showCaption,
  caption,
  key,
  original,
  edits,
  fileId,
}: ImagePayload): ImageNode {
  // Use a large value so the editor width becomes the effective constraint
  const effectiveMaxWidth = maxWidth ?? 10000;
  const node = new ImageNode(
    src,
    altText,
    effectiveMaxWidth,
    width,
    height,
    showCaption,
    caption,
    captionsEnabled,
    undefined,
    key
  );
  node.__original = original ?? "";
  node.__edits = original ? (edits ?? null) : null;
  node.__fileId = fileId ?? null;
  return $applyNodeReplacement(node);
}

export function $isImageNode(node: LexicalNode | null | undefined): node is ImageNode {
  return node instanceof ImageNode;
}
