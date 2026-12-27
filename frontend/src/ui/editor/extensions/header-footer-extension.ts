import { GetClipboardDataExtension } from "@lexical/clipboard";
import {
  $create,
  $createParagraphNode,
  $createRangeSelection,
  $findMatchingParent,
  $getChildCaret,
  $getEditor,
  $getRoot,
  $getSelection,
  $getSelectionSlotFrame,
  $getState,
  $hasUpdateTag,
  $isElementNode,
  $isRangeSelection,
  $isTextNode,
  $normalizeCaret,
  $setPointFromCaret,
  $setSelection,
  $setState,
  COMMAND_PRIORITY_CRITICAL,
  configExtension,
  createState,
  type DOMExportOutput,
  defineExtension,
  type EditorConfig,
  ElementNode,
  HISTORIC_TAG,
  type LexicalEditor,
  type LexicalNode,
  mergeRegister,
  type NodeKey,
  type PointType,
  RootNode,
  SELECT_ALL_COMMAND,
  SELECTION_CHANGE_COMMAND,
  TextNode,
} from "lexical";

import { type DateLook, writeDate } from "@/ui/editor/field-date";

/**
 * A document's headers and footers, and the fields written in them, as Word
 * keeps them. Each header or footer is a block of its own ahead of the text,
 * so it saves in the document's JSON and is written together live; the pages
 * draw it on every one it is for (`page-view.tsx`), and any other layout
 * leaves it out. How they are set is node state on the root, under Word's
 * names (`titlePg`, `evenAndOddHeaders`, `pgNumType`).
 */
export type HeaderFooterPart = "header" | "footer";

/** The pages one is for, as Word names them: the first, the even ones, or
 *  all that have none of their own. */
export type HeaderFooterType = "default" | "first" | "even";

const partState = createState("part", {
  parse: (value): HeaderFooterPart => (value === "footer" ? "footer" : "header"),
});

const typeState = createState("pages", {
  parse: (value): HeaderFooterType => (value === "first" || value === "even" ? value : "default"),
});

export class HeaderFooterNode extends ElementNode {
  $config() {
    return this.config("headerfooter", { extends: ElementNode });
  }

  getPart(): HeaderFooterPart {
    return $getState(this, partState);
  }

  getPages(): HeaderFooterType {
    return $getState(this, typeState);
  }

  createDOM(): HTMLElement {
    const element = document.createElement("div");
    element.dataset.headerFooter = this.getPart();
    element.dataset.pages = this.getPages();
    return element;
  }

  updateDOM(): false {
    return false;
  }

  // What is written in it stays in it, as in a table's cell.
  isShadowRoot(): true {
    return true;
  }

  canBeEmpty(): false {
    return false;
  }
}

export const $isHeaderFooterNode = (
  node: LexicalNode | null | undefined
): node is HeaderFooterNode => node instanceof HeaderFooterNode;

/** The header or footer a node is in, or is. */
export const $headerFooterOf = (node: LexicalNode): HeaderFooterNode | null =>
  $findMatchingParent(node, $isHeaderFooterNode);

/** The header or footer being written in. */
export function $selectedHeaderFooter(): HeaderFooterNode | null {
  const selection = $getSelection();
  const [node] = $isRangeSelection(selection)
    ? [selection.anchor.getNode()]
    : (selection?.getNodes() ?? []);
  return node ? $headerFooterOf(node) : null;
}

/** The document's text: its blocks without its headers and footers. */
export const $bodyBlocks = (): LexicalNode[] =>
  $getRoot()
    .getChildren()
    .filter((block) => !$isHeaderFooterNode(block));

export const $headersAndFooters = (): HeaderFooterNode[] =>
  $getRoot().getChildren().filter($isHeaderFooterNode);

export const $getHeaderFooter = (
  part: HeaderFooterPart,
  pages: HeaderFooterType
): HeaderFooterNode | undefined =>
  $headersAndFooters().find((node) => node.getPart() === part && node.getPages() === pages);

/** The one there is, or a new blank one. */
export function $ensureHeaderFooter(
  part: HeaderFooterPart,
  pages: HeaderFooterType
): HeaderFooterNode {
  const now = $getHeaderFooter(part, pages);
  if (now) return now;
  const node = $create(HeaderFooterNode).append($createParagraphNode());
  $setState(node, partState, part);
  $setState(node, typeState, pages);
  $getRoot().splice(0, 0, [node]);
  return node;
}

export interface HeaderFooterSetup {
  /** The first page has a header and a footer of its own. */
  firstPage: boolean;
  /** So do the even pages. */
  evenPages: boolean;
  /** The number of the first page. */
  start: number;
}

/** The highest number a document can start from. */
export const LAST_START = 9999;

const firstPageState = createState("titlePg", {
  parse: (value): true | undefined => (value === true ? true : undefined),
});

const evenPagesState = createState("evenAndOddHeaders", {
  parse: (value): true | undefined => (value === true ? true : undefined),
});

const numberingState = createState("pgNumType", {
  parse: (value): { start: number } | undefined => {
    const { start } = (value ?? {}) as { start?: unknown };
    return Number.isInteger(start) && (start as number) >= 0 && (start as number) <= LAST_START
      ? { start: start as number }
      : undefined;
  },
  isEqual: (a, b) => a?.start === b?.start,
});

export function $getHeaderFooterSetup(): HeaderFooterSetup {
  const root = $getRoot();
  return {
    firstPage: $getState(root, firstPageState) === true,
    evenPages: $getState(root, evenPagesState) === true,
    start: $getState(root, numberingState)?.start ?? 1,
  };
}

export function $setHeaderFooterSetup({ firstPage, evenPages, start }: Partial<HeaderFooterSetup>) {
  const root = $getRoot();
  if (firstPage !== undefined) $setState(root, firstPageState, firstPage || undefined);
  if (evenPages !== undefined) $setState(root, evenPagesState, evenPages || undefined);
  if (start !== undefined) $setState(root, numberingState, start === 1 ? undefined : { start });
}

/** Which header and footer the page at `index` shows. */
export const headerFooterOn = (
  index: number,
  { firstPage, evenPages, start }: HeaderFooterSetup
): HeaderFooterType => {
  if (firstPage && index === 0) return "first";
  return evenPages && (start + index) % 2 === 0 ? "even" : "default";
};

/** What a field stands for, under Word's names: its page's number, how many
 *  pages there are, the name of the file, or today's date. */
export const FIELDS = ["PAGE", "NUMPAGES", "FILENAME", "DATE"] as const;
export type Field = (typeof FIELDS)[number];

const fieldState = createState("field", {
  parse: (value): Field => FIELDS.find((field) => field === value) ?? "PAGE",
});

/** How a date is written, for a field that is one. */
const dateState = createState("date", {
  parse: (value): DateLook | undefined => {
    const { format, lang } = (value ?? {}) as Partial<Record<keyof DateLook, unknown>>;
    return typeof format === "string" && typeof lang === "string" ? { format, lang } : undefined;
  },
  isEqual: (a, b) => a?.format === b?.format && a?.lang === b?.lang,
});

/** A field has no letters of its own: its page draws what it says
 *  (`editor-theme.css`). */
const NO_LETTERS = "\u200b";
const isNoLetters = (letter: string) => letter === NO_LETTERS;

/** A field, which is formatted and deleted as one letter is. */
export class FieldNode extends TextNode {
  $config() {
    return this.config("field", { extends: TextNode });
  }

  getField(): Field {
    return $getState(this, fieldState);
  }

  createDOM(config: EditorConfig, editor?: LexicalEditor): HTMLElement {
    const element = super.createDOM(config, editor);
    element.dataset.field = this.getField();
    const date = $getState(this, dateState);
    // As of when the page was opened, as Word updates it.
    if (this.getField() === "DATE" && date) element.dataset.says = writeDate(date);
    return element;
  }

  /** What it says where it is on the page, which only the page knows. */
  says(editor: LexicalEditor): string {
    const element = editor.getElementByKey(this.getKey());
    if (!element) return "";
    const drawn = () => getComputedStyle(element, "::before").content;
    return element.dataset.says ?? drawn().slice(1, -1).replace(/\\(.)/g, "$1");
  }

  // Copied elsewhere, it is the words it showed.
  exportDOM(editor: LexicalEditor): DOMExportOutput {
    const output = super.exportDOM(editor);
    let inner = output.element as HTMLElement;
    while (inner.firstElementChild) inner = inner.firstElementChild as HTMLElement;
    inner.textContent = this.says(editor);
    return output;
  }

  canInsertTextBefore(): boolean {
    return false;
  }

  canInsertTextAfter(): boolean {
    return false;
  }
}

export function $createFieldNode(field: Field, date?: DateLook): FieldNode {
  const node = $create(FieldNode).setTextContent(NO_LETTERS).setMode("token");
  if (date) $setState(node, dateState, date);
  return $setState(node, fieldState, field);
}

/** Put one end of a selection at the edge of a header or footer, or of the
 *  text. */
function $setAtEdge(point: PointType, side: HeaderFooterNode | null, end: boolean) {
  const blocks = side ? [side] : $bodyBlocks();
  const block = blocks.at(end ? -1 : 0);
  if ($isElementNode(block)) {
    $setPointFromCaret(point, $normalizeCaret($getChildCaret(block, end ? "previous" : "next")));
  } else {
    point.set("root", (block?.getIndexWithinParent() ?? 0) + (end ? 1 : 0), "element");
  }
}

/** Select all of the header, the footer or the text the caret is in. */
function $selectSide() {
  const selection = $createRangeSelection();
  const side = $selectedHeaderFooter();
  $setAtEdge(selection.anchor, side, false);
  $setAtEdge(selection.focus, side, true);
  $setSelection(selection);
}

/** The text and each header and footer are written apart, so a selection
 *  stays in the one it started in. Only the one the page shows is
 *  selected: a browser's own Select all can start in one it does not show. */
function $keepApart(editor: LexicalEditor) {
  // Undo puts the caret where the change was, and that opens it.
  if ($hasUpdateTag(HISTORIC_TAG)) return;
  const selection = $getSelection();
  if (!$isRangeSelection(selection)) return;
  const { anchor, focus } = selection;
  const first = $headersAndFooters().length;
  const place = (point: PointType) => {
    const part = $headerFooterOf(point.getNode());
    const shown = part && editor.getElementByKey(part.getKey())?.dataset.editing !== undefined;
    const side = shown ? part : null;
    return { side, ahead: part ? !side : point.key === "root" && point.offset < first };
  };
  const [from, to] = [place(anchor), place(focus)];
  const backward = selection.isBackward();
  if (from.ahead) $setAtEdge(anchor, null, false);
  if (from.side !== to.side) $setAtEdge(focus, from.side, !backward);
  else if (to.ahead) $setAtEdge(focus, null, false);
}

export const HeaderFooterExtension = defineExtension({
  name: "@initiative/header-footer",
  nodes: [HeaderFooterNode, FieldNode],
  dependencies: [
    configExtension(GetClipboardDataExtension, {
      $exportMimeType: {
        "text/plain": [
          (selection, next) => {
            const text = next();
            const editor = $getEditor();
            const words = (selection?.getNodes() ?? []).flatMap((node) => {
              if (node instanceof FieldNode) return [node.says(editor)];
              // A space of no width somebody wrote stays one.
              return $isTextNode(node) ? [...node.getTextContent()].filter(isNoLetters) : [];
            });
            return text && text.replaceAll(NO_LETTERS, () => words.shift() ?? "");
          },
        ],
      },
    }),
  ],
  register: (editor) => {
    let open: NodeKey | null = null;
    return mergeRegister(
      // There is always text to write in beside them.
      editor.registerNodeTransform(RootNode, (root) => {
        if (root.getChildrenSize() && !$bodyBlocks().length) root.append($createParagraphNode());
      }),
      // Two people can each add the same one: what was written in both is kept.
      editor.registerNodeTransform(HeaderFooterNode, (node) => {
        const first = $getHeaderFooter(node.getPart(), node.getPages());
        if (!first || first.is(node)) return;
        first.append(...node.getChildren());
        node.remove();
      }),
      // The caret in one opens it. A browser puts none in what it does not
      // show, so the caret goes there again once it does.
      editor.registerUpdateListener(({ editorState }) => {
        const key = editorState.read(() => $selectedHeaderFooter()?.getKey() ?? null);
        if (key === open) return;
        delete editor.getElementByKey(open ?? "")?.dataset.editing;
        open = key;
        const element = editor.getElementByKey(key ?? "");
        if (!element) return;
        element.dataset.editing = "";
        editor.update(() => $setSelection($getSelection()?.clone() ?? null));
      }),
      editor.registerCommand(
        SELECT_ALL_COMMAND,
        () => {
          if (!$headersAndFooters().length || $getSelectionSlotFrame($getSelection())) return false;
          $selectSide();
          return true;
        },
        COMMAND_PRIORITY_CRITICAL
      ),
      editor.registerCommand(
        SELECTION_CHANGE_COMMAND,
        () => {
          $keepApart(editor);
          return false;
        },
        COMMAND_PRIORITY_CRITICAL
      )
    );
  },
});
