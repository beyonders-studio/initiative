/**
 * The document editor without a page, for the server.
 *
 * Built on its own by `scripts/build-editor-server.mjs` and run in an embedded
 * engine (`backend/app/services/editor_worker.py`), so the server reads and
 * writes a document's Yjs state with the same nodes, in the same shape, as the
 * browser does. It binds a headless editor to a Yjs document the way Lexical
 * documents for a server (`@lexical/yjs` with a provider that does nothing).
 *
 * States cross the boundary as hex, and the caller names the Yjs client a
 * state is written as.
 */
import { buildEditorFromExtensions, getExtensionDependencyFromEditor } from "@lexical/extension";
import {
  type Binding,
  createBinding,
  type Provider,
  syncLexicalUpdateToYjs,
  syncYjsChangesToLexical,
} from "@lexical/yjs";
import {
  $createLineBreakNode,
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  $isElementNode,
  $isTextNode,
  $parseSerializedNode,
  type ElementNode,
  type LexicalEditor,
  type LexicalNode,
  type SerializedLexicalNode,
} from "lexical";
import {
  applyUpdate,
  Doc,
  encodeStateAsUpdate,
  encodeStateVector,
  type Transaction,
  type YEvent,
  type Text as YText,
} from "yjs";

import type { SmartChipState } from "@/api/generated/initiativeAPI.schemas";
import { InitiativeExtension } from "@/components/editor/initiative-extension";
import { readDisplay, readQuery, taskQueryParams } from "@/lib/embeds";
import { kitRecords } from "@/lib/kitRecords";
import { TASK_COLUMNS } from "@/lib/layouts/tasks";
import { chipDate, chipDisplay } from "@/lib/smartChips";
import { parseSpreadsheetContent } from "@/lib/spreadsheet/content";
import { parseKey } from "@/lib/spreadsheet/coords";
import { filteredRows } from "@/lib/spreadsheet/filters";
import { createEvaluator, evaluatorWorkbook } from "@/lib/spreadsheet/formula";
import { startFormulaEngine } from "@/lib/spreadsheet/formula-engine";
import { isFormula } from "@/lib/spreadsheet/formula-refs";
import { readRange } from "@/lib/spreadsheet/range";
import { tableNameKey, withoutTable } from "@/lib/spreadsheet/table-refs";
import { namedTables, tableBody } from "@/lib/spreadsheet/tables";
import { renderContent, sheetsRoot, writeWorkbook } from "@/lib/spreadsheet/workbookDoc";
import { normalizeQueryRows } from "@/lib/widgets/normalize";
import { BUILTIN_WIDGETS } from "@/lib/widgets/registry";
import { COLLAB_EXCLUDED_PROPERTIES, documentExtension } from "@/ui/editor/document-extension";
import { MarkdownShortcutsExtension } from "@/ui/editor/extensions/markdown-shortcuts-extension";
import { type DateLook, writeDate } from "@/ui/editor/field-date";
import { readFormat } from "@/ui/editor/nodes/format-state";
import {
  holdsSuggestions,
  type SerializedNode,
  settled,
  unitsIn,
} from "@/ui/editor/suggestions/settled";
import { $importMarkdown } from "@/ui/editor/transformers/markdown-list-transformer";
import { setHost } from "@/ui/host";
import { getContrastingTextColor } from "@/ui/lib/contrast";
import {
  drawPreset,
  formOf,
  isLinePresetShape,
  isOpenPresetShape,
  isPresetShape,
} from "@/ui/preset-shapes";
import { readCell, renderCell } from "@/ui/scene/format";
import type { TableCell } from "@/ui/scene/sceneSpec";
import { validateScene } from "@/ui/scene/validateScene";
import { type TableShape, type TableStyleSpec, tableCellLook } from "@/ui/table-style";

setHost(kitRecords);

/** The id the browser's `CollaborationPlugin` binds under. */
const ROOT_ID = "main";

const toHex = (bytes: Uint8Array) =>
  Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");

const fromHex = (hex: string) => {
  const bytes = new Uint8Array(hex.length / 2);
  for (let i = 0; i < bytes.length; i++) {
    bytes[i] = Number.parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  }
  return bytes;
};

function silentProvider(): Provider {
  const nothing = () => {};
  return {
    awareness: {
      getLocalState: () => null,
      getStates: () => new Map(),
      off: nothing,
      on: nothing,
      setLocalState: nothing,
      setLocalStateField: nothing,
    },
    connect: nothing,
    disconnect: nothing,
    off: nothing,
    on: nothing,
  } as unknown as Provider;
}

function withEditor<T>(clientId: number | null, use: (editor: LexicalEditor, doc: Doc) => T): T {
  const editor = buildEditorFromExtensions(
    // Content the editor cannot read is refused rather than written as an
    // empty document.
    documentExtension({
      collaborative: true,
      editable: false,
      onError: (error) => {
        throw error;
      },
      extension: InitiativeExtension,
    })
  );
  const doc = new Doc();
  if (clientId !== null) doc.clientID = clientId;
  const provider = silentProvider();
  const binding: Binding = createBinding(
    editor,
    provider,
    ROOT_ID,
    doc,
    new Map([[ROOT_ID, doc]]),
    COLLAB_EXCLUDED_PROPERTIES
  );
  const stopUpdates = editor.registerUpdateListener(
    ({ dirtyElements, dirtyLeaves, editorState, normalizedNodes, prevEditorState, tags }) => {
      if (!tags.has("skip-collab")) {
        syncLexicalUpdateToYjs(
          binding,
          provider,
          prevEditorState,
          editorState,
          dirtyElements,
          dirtyLeaves,
          normalizedNodes,
          tags
        );
      }
    }
  );
  const observer = (events: Array<YEvent<YText>>, transaction: Transaction) => {
    if (transaction.origin !== binding) {
      syncYjsChangesToLexical(binding, provider, events, false);
    }
  };
  binding.root.getSharedType().observeDeep(observer);
  try {
    return use(editor, doc);
  } finally {
    binding.root.getSharedType().unobserveDeep(observer);
    stopUpdates();
    editor.dispose();
  }
}

/**
 * A document's Yjs state, from its editor JSON, or with one empty paragraph
 * when it has none — what the browser's editor starts a new document with.
 */
function bootstrap(json: string | null, clientId: number): string {
  return withEditor(clientId, (editor, doc) => {
    if (json === null) {
      editor.update(() => $getRoot().append($createParagraphNode()), { discrete: true });
    } else {
      editor.setEditorState(editor.parseEditorState(json), { tag: "history-merge" });
    }
    return toHex(encodeStateAsUpdate(doc));
  });
}

function load(editor: LexicalEditor, doc: Doc, state: string) {
  applyUpdate(doc, fromHex(state), { isUpdateRemote: true });
  editor.update(() => {}, { discrete: true });
}

/** The editor JSON a Yjs state reads as: as it stands, without the
 *  suggestions in it, or, `withSuggestions`, as the live editor holds it.
 *  Nothing it does is kept. */
function render(state: string, withSuggestions: boolean): string {
  return withEditor(null, (editor, doc) => {
    load(editor, doc, state);
    const json = editor.getEditorState().toJSON();
    return JSON.stringify(
      withSuggestions ? json : { ...json, root: settled(json.root as SerializedNode) }
    );
  });
}

type Serialized = SerializedLexicalNode & { children?: Serialized[]; text?: string };

/** A node as a comparison sees it: its JSON with keys in order, without
 *  default values, which a parsed node leaves out and a node read from Yjs
 *  spells out, and without `direction`, which the browser works out as it
 *  draws the text and the server, drawing nothing, never does. */
const keyOf = (node: Serialized, without?: "children" | "text") =>
  JSON.stringify(node, (key, value) => {
    if (
      key !== "" &&
      (key === without ||
        key === "direction" ||
        value === 0 ||
        value === "" ||
        value === null ||
        value === false ||
        value === "normal")
    ) {
      return undefined;
    }
    if (value && typeof value === "object" && !Array.isArray(value)) {
      return Object.fromEntries(Object.entries(value).sort(([a], [b]) => (a < b ? -1 : 1)));
    }
    return value;
  });

/** Past this many pairs to compare, the changed middle of a run is matched
 *  by position rather than searched for blocks that moved. */
const MATCH_LIMIT = 1_000_000;

/** Pairs `[i, j]` of equal keys in `was` and `next`, in order, as many as
 *  there can be: the children a change kept, wherever they now sit. The
 *  unchanged ends are paired first, so only what lies between them is
 *  searched. */
function unchangedPairs(was: string[], next: string[]): Array<[number, number]> {
  let head = 0;
  while (head < was.length && head < next.length && was[head] === next[head]) head++;
  let tail = 0;
  while (
    tail < was.length - head &&
    tail < next.length - head &&
    was[was.length - 1 - tail] === next[next.length - 1 - tail]
  ) {
    tail++;
  }
  const pairs: Array<[number, number]> = [];
  for (let k = 0; k < head; k++) pairs.push([k, k]);
  const midWas = was.slice(head, was.length - tail);
  const midNext = next.slice(head, next.length - tail);
  if (midWas.length * midNext.length <= MATCH_LIMIT) {
    const longest = Array.from({ length: midWas.length + 1 }, () =>
      new Array<number>(midNext.length + 1).fill(0)
    );
    for (let i = midWas.length - 1; i >= 0; i--) {
      for (let j = midNext.length - 1; j >= 0; j--) {
        longest[i][j] =
          midWas[i] === midNext[j]
            ? longest[i + 1][j + 1] + 1
            : Math.max(longest[i + 1][j], longest[i][j + 1]);
      }
    }
    let i = 0;
    let j = 0;
    while (i < midWas.length && j < midNext.length) {
      if (midWas[i] === midNext[j]) {
        pairs.push([head + i, head + j]);
        i++;
        j++;
      } else if (longest[i + 1][j] >= longest[i][j + 1]) {
        i++;
      } else {
        j++;
      }
    }
  }
  for (let k = tail; k > 0; k--) pairs.push([was.length - k, next.length - k]);
  return pairs;
}

/**
 * Make `parent`'s children, whose JSON is `was`, read as `next`. Children a
 * change kept stay as they are, wherever they now sit. Between them, a run
 * with as many children on each side is reconciled child by child, and any
 * other run is replaced.
 *
 * `standing`: `next` was written by somebody who read the document as it
 * stands (`render`), so each child is matched as it stands, at every depth.
 * One the write leaves alone keeps the suggestions in it, and one it changes
 * takes the words as written. Blocks that stand as something else only
 * together (`unitsIn`) are matched together, with all that they stand as.
 */
function $reconcileChildren(
  parent: ElementNode,
  was: Serialized[],
  next: Serialized[],
  standing: boolean
) {
  const asItStands = standing && was.some((node) => holdsSuggestions(node as SerializedNode));
  const units = asItStands ? unitsIn(was as SerializedNode[]) : was.map((_, index) => [index]);
  const standingKeys = (nodes: Serialized[]) =>
    (settled({ type: "root", children: nodes } as SerializedNode).children ?? []).map((node) =>
      keyOf(node as Serialized)
    );
  /** What each unit stands as, a key a block. */
  const stands = units.map((unit) =>
    asItStands ? standingKeys(unit.map((index) => was[index])) : [keyOf(was[unit[0]])]
  );
  const nextKeys = next.map((node) => (asItStands ? standingKeys([node]).join("\n") : keyOf(node)));
  /** The units whose every block is in `next`, side by side, with where. */
  const matched: Array<[number, number]> = [];
  const place = new Map(unchangedPairs(stands.flat(), nextKeys));
  let at = 0;
  stands.forEach((keys, unit) => {
    const start = place.get(at);
    if (start !== undefined && keys.every((_, k) => place.get(at + k) === start + k)) {
      matched.push([unit, start]);
    }
    at += keys.length;
  });
  // A write that brings suggestions of its own is what the child reads as.
  const kept = (unit: number[], items: Serialized[]) =>
    !asItStands ||
    !items.some((item) => holdsSuggestions(item as SerializedNode)) ||
    (unit.length === 1 && items.length === 1 && keyOf(was[unit[0]]) === keyOf(items[0]));
  const nodes = parent.getChildren();
  let previous: LexicalNode | null = null;
  const put = (node: LexicalNode) => {
    if (previous) previous.insertAfter(node);
    else {
      const first = parent.getFirstChild();
      if (first) first.insertBefore(node);
      else parent.append(node);
    }
    previous = node;
  };
  // A parent this empties stays, the new children going into it next, even
  // one Lexical removes once empty, as it does a list.
  const replace = (unitsGone: number[][], items: Serialized[]) => {
    for (const unit of unitsGone) for (const index of unit) nodes[index].remove(true);
    for (const node of items) put($parseSerializedNode(node));
  };
  const settle = (fromWas: number, toWas: number, fromNext: number, toNext: number) => {
    const between = units.slice(fromWas, toWas);
    if (toWas - fromWas === toNext - fromNext && between.every((unit) => unit.length === 1)) {
      between.forEach(([index], k) => {
        previous = $reconcile(nodes[index], was[index], next[fromNext + k], standing);
      });
      return;
    }
    replace(between, next.slice(fromNext, toNext));
  };
  let i = 0;
  let j = 0;
  for (const [keptWas, keptNext] of matched) {
    settle(i, keptWas, j, keptNext);
    const unit = units[keptWas];
    const items = next.slice(keptNext, keptNext + stands[keptWas].length);
    if (kept(unit, items)) previous = nodes[unit[unit.length - 1]];
    else replace([unit], items);
    i = keptWas + 1;
    j = keptNext + items.length;
  }
  settle(i, units.length, j, next.length);
}

/** Make `node`, whose JSON is `was`, read as `next`: an element of the same
 *  kind keeps itself and reconciles its children, a text of the same kind has
 *  only its changed characters spliced, and anything else is replaced.
 *  Returns the node that now stands where `node` did. */
function $reconcile(
  node: LexicalNode,
  was: Serialized,
  next: Serialized,
  standing: boolean
): LexicalNode {
  if (keyOf(was) === keyOf(next)) return node;
  if (
    $isElementNode(node) &&
    Array.isArray(was.children) &&
    Array.isArray(next.children) &&
    keyOf(was, "children") === keyOf(next, "children")
  ) {
    $reconcileChildren(node, was.children, next.children, standing);
    return node;
  }
  if ($isTextNode(node) && keyOf(was, "text") === keyOf(next, "text")) {
    const from = node.getTextContent();
    const to = next.text ?? "";
    let start = 0;
    while (start < from.length && start < to.length && from[start] === to[start]) start++;
    let end = 0;
    while (
      end < from.length - start &&
      end < to.length - start &&
      from[from.length - 1 - end] === to[to.length - 1 - end]
    ) {
      end++;
    }
    node.spliceText(start, from.length - start - end, to.slice(start, to.length - end));
    return node;
  }
  return node.replace($parseSerializedNode(next));
}

/**
 * The Yjs update that makes a state read as `json`, written as the named
 * client. Only what changed is rewritten — down to the characters of a text
 * — so it merges with edits made to the same state elsewhere as a person's
 * own typing would.
 */
function apply(state: string, json: string, clientId: number, replaces: boolean): string {
  return withEditor(clientId, (editor, doc) => {
    load(editor, doc, state);
    const before = encodeStateVector(doc);
    const was = editor.getEditorState().toJSON().root as Serialized;
    const next = (JSON.parse(json) as { root: Serialized }).root;
    // A version put back from history is the document whole, its suggestions
    // with it.
    editor.update(
      () => {
        const root = $getRoot();
        // The page's size, margins and hyphenation sit on the root itself.
        if (keyOf(was, "children") !== keyOf(next, "children")) root.updateFromJSON(next as never);
        $reconcileChildren(root, was.children ?? [], next.children ?? [], !replaces);
      },
      { discrete: true }
    );
    return toHex(encodeStateAsUpdate(doc, before));
  });
}

/**
 * The editor JSON a text reads as: Markdown through the transformers the
 * editor's own Markdown view uses, or, `plain`, as paragraphs, split at blank
 * lines, with each line kept.
 */
function fromMarkdown(text: string, plain: boolean): string {
  return withEditor(null, (editor) => {
    const { output: transformers } = getExtensionDependencyFromEditor(
      editor,
      MarkdownShortcutsExtension
    );
    editor.update(
      () => {
        const root = $getRoot();
        root.clear();
        if (plain) {
          for (const block of text.replace(/\r\n?/g, "\n").split(/\n{2,}/)) {
            const paragraph = $createParagraphNode();
            block.split("\n").forEach((line, index) => {
              if (index > 0) paragraph.append($createLineBreakNode());
              if (line) paragraph.append($createTextNode(line));
            });
            root.append(paragraph);
          }
        } else {
          $importMarkdown(text, transformers);
        }
        if (root.getChildrenSize() === 0) root.append($createParagraphNode());
      },
      { discrete: true }
    );
    return JSON.stringify(editor.getEditorState().toJSON());
  });
}

/** A spreadsheet's Yjs state written as a Yjs client of its own, starting from
 *  `state` (none: an empty document) and made to read as the saved content
 *  `json`: the state itself, or with `state`, the update that does it. Only
 *  the entries that differ are written (`lib/spreadsheet/workbookDoc.ts`). */
function sheetWrite(state: string | null, json: string, clientId: number): string {
  const doc = new Doc();
  doc.clientID = clientId;
  if (state !== null) applyUpdate(doc, fromHex(state));
  const before = encodeStateVector(doc);
  const { sheets, tableStyles = {} } = parseSpreadsheetContent(JSON.parse(json));
  writeWorkbook(doc, sheets, { replace: true, tableStyles });
  return toHex(state === null ? encodeStateAsUpdate(doc) : encodeStateAsUpdate(doc, before));
}

/** What a spreadsheet's Yjs state reads as, as `sheetNormalize` answers it, or
 *  `null` when it holds no workbook. The state is its clients' to write, so it
 *  is held to the rules a saved workbook is. */
function sheetRender(state: string): string {
  const doc = new Doc();
  applyUpdate(doc, fromHex(state));
  if (sheetsRoot(doc).size === 0) return "null";
  return sheetNormalize(JSON.stringify(renderContent(doc)));
}

/** What the API answers for content that is no workbook: the value of
 *  `FileMessages.SPREADSHEET_INVALID_PAYLOAD` (`backend/app/core/messages.py`). */
const NO_WORKBOOK = "FILE_SPREADSHEET_INVALID_PAYLOAD";

/** `json` with a character no text can hold in place of each half of one (an
 *  escaped surrogate without its other half), which the database refuses. */
const withoutHalves = (json: string): string =>
  /\\ud[89a-f]/i.test(json)
    ? json.replace(
        /\\(?:ud[89ab][0-9a-f]{2}\\ud[c-f][0-9a-f]{2}|ud[89a-f][0-9a-f]{2}|.)/gi,
        (each) => (each.length === 6 ? "\\ufffd" : each)
      )
    : json;

/** A spreadsheet's content as it is saved, `{content}`, or `{refused}` with the
 *  error to answer where saving it would lose something
 *  (`lib/spreadsheet/content.ts`). The caller still checks its widgets: what each
 *  holds, that there are no more than a workbook has, and that no two sheets
 *  have one of the same id. */
function sheetNormalize(content: string): string {
  const refuse = () => {
    throw new SyntaxError(NO_WORKBOOK);
  };
  try {
    return JSON.stringify({
      content: parseSpreadsheetContent(JSON.parse(withoutHalves(content)), refuse),
    });
  } catch (error) {
    // Python also writes `NaN` and `Infinity`, which are no JSON.
    if (error instanceof SyntaxError) return JSON.stringify({ refused: NO_WORKBOOK });
    throw error;
  }
}

/** A range of a spreadsheet's stored content, as a dashboard statement reads
 *  it (`lib/spreadsheet/range.ts`). */
function sheetRange(content: string, range: string | null): string {
  return JSON.stringify(readRange(JSON.parse(content), range));
}

/** Start the formula engine from its WebAssembly module, base64-encoded. The
 *  worker does this before the first spreadsheet it reads. It answers, as the server's engine
 *  takes no call that gives nothing. */
function startFormulas(wasm: string): boolean {
  const { fromBase64 } = Uint8Array as unknown as {
    fromBase64: (text: string) => Uint8Array<ArrayBuffer>;
  };
  startFormulaEngine(new WebAssembly.Module(fromBase64(wasm)));
  return true;
}

/**
 * What each formula cell of a spreadsheet's stored content shows, as the grid
 * shows it, and each cell its results fill: per sheet, in the content's order,
 * `cells`, `{value}` or `{error}` by `"r:c"` key, with `fills: [rows, cols]`
 * where it is more than its own cell; and `hidden`, the rows its filters hide. Where
 * the grid's evaluator does not know a function, the value the app the workbook
 * came from last computed (`cached`) stands in. `only` names the one sheet
 * that is wanted; the others are left empty.
 */
function sheetValues(content: string, only: number | null): string {
  const { sheets } = parseSpreadsheetContent(JSON.parse(content));
  const workbook = evaluatorWorkbook(sheets, sheets[0].id);
  const evaluator = createEvaluator(workbook);
  try {
    return JSON.stringify(
      sheets.map(({ id, tables = {} }, index) => {
        if (only !== null && index !== only) return { cells: {}, hidden: [] };
        const valueAt = (row: number, col: number) => {
          const { error, value } = evaluator.evaluate(row, col, id);
          return error ?? value;
        };
        return {
          cells: Object.fromEntries(
            Array.from(evaluator.results(id), ([key, { value, error, fills }]) => [
              key,
              { ...(error ? { error } : { value }), fills },
            ])
          ),
          hidden: Object.values(tables).flatMap((table) =>
            filteredRows(tableBody(table), table.filters, valueAt)
          ),
        };
      })
    );
  } finally {
    evaluator.close();
  }
}

/** The formulas of a spreadsheet's stored content that name one of `tables`,
 *  each with the cells that name stands for: per sheet, in the content's order,
 *  by `"r:c"` key. */
function sheetWithoutTables(content: string, tables: string): string {
  const { sheets } = parseSpreadsheetContent(JSON.parse(content));
  const names = new Set((JSON.parse(tables) as string[]).map(tableNameKey));
  const named = namedTables(evaluatorWorkbook(sheets, sheets[0].id).sheets).filter(({ name }) =>
    names.has(tableNameKey(name))
  );
  return JSON.stringify(
    sheets.map(({ id, cells }) =>
      Object.fromEntries(
        Object.entries(cells).flatMap(([key, formula]) => {
          const at = parseKey(key);
          if (!at || !isFormula(formula)) return [];
          const plain = named.reduce(
            (text, table) =>
              withoutTable(text, table, { sheet: id, row: at[0], col: at[1] }, (cells) => cells),
            formula
          );
          return plain === formula ? [] : [[key, plain]];
        })
      )
    )
  );
}

/**
 * What a table's style draws on its cells, as the page draws it, for an export:
 * `cells`, each `[row, column, rows, columns, stripe]` (`tableCellLook`),
 * answered as the different `looks` and the index of each cell's.
 */
function tableLooks(json: string): string {
  const { parts, shape, cells } = JSON.parse(json) as {
    parts: TableStyleSpec["parts"];
    shape: TableShape;
    cells: [number, number, number, number, number][];
  };
  const spec = { name: "", look: "", role: "", parts };
  const looks = new Map<string, number>();
  const drawn = cells.map(([top, left, rows, cols, stripe]) => {
    const at = { top, left, bottom: top + rows - 1, right: left + cols - 1 };
    const look = JSON.stringify(tableCellLook(spec, shape, at, stripe));
    if (!looks.has(look)) looks.set(look, looks.size);
    return looks.get(look);
  });
  return `{"looks":[${[...looks.keys()].join()}],"cells":${JSON.stringify(drawn)}}`;
}

/** Dates written as the page writes them, at `now`, a moment as its reader's
 *  clock shows it. */
function writeDates(json: string): string {
  const { dates, now } = JSON.parse(json) as { dates: DateLook[]; now: string };
  return JSON.stringify(dates.map((date) => writeDate(date, new Date(now))));
}

/**
 * Document shapes drawn as the page draws them (`ui/preset-shapes.ts`), for an
 * export: `[{shape, width, height, fill, ...format}]`, the fill as hex or null
 * and the format as the node keeps it (`format-state.ts`), answered in order
 * with the preset drawn (a rectangle for a name the page does not know),
 * whether it is open, its paths, arrowheads, text box and bounds, the text
 * color that reads on its fill (null for an open shape or none), and the
 * form and arrowheads it was drawn with, those it could not use left out.
 */
function drawShapes(json: string): string {
  const shapes = JSON.parse(json) as Array<{
    shape: string;
    width: number;
    height: number;
    fill: string | null;
  }>;
  return JSON.stringify(
    shapes.map(({ shape, width, height, fill, ...stored }) => {
      const preset = isPresetShape(shape) ? shape : "rect";
      const open = isOpenPresetShape(preset);
      const format = readFormat(stored);
      const line = isLinePresetShape(preset);
      return {
        shape: preset,
        open,
        ink: (!open && getContrastingTextColor(fill)) || null,
        ...drawPreset(preset, width, height, {
          ...format,
          strokeWidth: format.outlineWidth,
        }),
        adjustments: formOf(preset, format.adjustments),
        headEnd: line ? format.headEnd : null,
        tailEnd: line ? format.tailEnd : null,
      };
    })
  );
}

/** The built-in table widget's `render`, from the source the page runs in its
 *  sandbox. Ours, so it runs here as it is. */
const renderTable = new Function(`${BUILTIN_WIDGETS.table}\nreturn render;`)() as (
  data: unknown,
  config: unknown,
  context: { locale: string }
) => unknown;

/**
 * Table widgets drawn as the page draws them, for an export: for each
 * `{columns, rows, truncated, options}`, a statement's answer and the widget's
 * options, `{columns: [{label, end}], rows: [[text]]}`, with `capped`, the
 * count of rows read, when more matched; `{empty}`, the line the widget shows
 * when it has nothing to; or null for one it could not draw. Read in `locale`,
 * its moments in `zone`.
 */
function widgetTables(json: string): string {
  const { tables, locale, zone } = JSON.parse(json) as {
    tables: Array<{
      columns: Parameters<typeof normalizeQueryRows>[0];
      rows: unknown[][];
      truncated: boolean;
      options: Record<string, unknown>;
    }>;
    locale: string;
    zone: string;
  };
  const reading = { locale, timeZone: zone };
  return JSON.stringify(
    tables.map(({ columns, rows, truncated, options }) => {
      const written = renderTable(
        { source: "rows", ...normalizeQueryRows(columns, rows) },
        options,
        { locale }
      ) as { scene?: { rows?: Array<Record<string, TableCell>> } };
      const drawn = validateScene(written);
      if (!drawn.ok) return null;
      const { scene } = drawn.spec;
      if (scene.kind === "empty") return { empty: scene.message ?? "" };
      if (scene.kind !== "table") return null;
      return {
        columns: scene.columns.map((column) => ({
          label: column.label ?? column.key,
          end: column.align === "end",
        })),
        rows: scene.rows.map((row, index) =>
          scene.columns.map((column) => {
            const cell = readCell(row[column.key] ?? null);
            // A scene cuts text to what a cell on the page has room for; a
            // printed cell wraps, so it takes all the widget wrote.
            const whole = readCell(written.scene?.rows?.[index]?.[column.key] ?? null).value;
            const value = typeof whole === "string" ? whole : cell.value;
            return renderCell(value, cell.format ?? column.format, reading);
          })
        ),
        ...(truncated ? { capped: renderCell(rows.length, undefined, reading) } : {}),
      };
    })
  );
}

/**
 * Task embeds as the task list is asked for them, for an export: for each
 * `{query, display}` as its node keeps them, `{mode, columns, initiative_id,
 * project_id, params}`, or null for one that names no tasks. `days` is where
 * each day from today starts for the person exporting, which its due window is
 * counted in.
 */
function taskEmbeds(json: string): string {
  const { embeds, days } = JSON.parse(json) as {
    embeds: Array<{ query: unknown; display: unknown }>;
    days: string[];
  };
  return JSON.stringify(
    embeds.map((embed) => {
      const query = readQuery(embed.query);
      if (!query) return null;
      const { mode, columns = TASK_COLUMNS } = readDisplay(embed.display);
      const { initiative_id, project_id } = query;
      const params = taskQueryParams(query, 1, false, (offset) => days[offset]);
      return { mode, columns, initiative_id, project_id, params };
    })
  );
}

/** The words the page writes on each smart chip, from its state as the API
 *  answers it: a date in `locale` on `zone`'s clock, `none` for nothing. */
function smartChips(json: string): string {
  const { chips, locale, zone, none } = JSON.parse(json) as {
    chips: SmartChipState[];
    locale: string;
    zone: string;
    none: string;
  };
  return JSON.stringify(
    chips.map((chip) => chipDisplay("", chip, (iso) => chipDate(iso, locale, zone), none).text)
  );
}

(globalThis as { serverEditor?: unknown }).serverEditor = {
  apply,
  bootstrap,
  drawShapes,
  writeDates,
  fromMarkdown,
  render,
  sheetNormalize,
  sheetRange,
  sheetRender,
  sheetValues,
  tableLooks,
  sheetWithoutTables,
  sheetWrite,
  smartChips,
  startFormulas,
  taskEmbeds,
  widgetTables,
};
