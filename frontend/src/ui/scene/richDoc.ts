/**
 * The check a `rich` node's editor JSON passes before the kit's editor draws
 * it, at the same trust boundary as the rest of a scene.
 *
 * Like `validateScene`, it rebuilds rather than inspects: each node is copied
 * from the keys that are plain values, its children through this same check.
 * So a node draws only as one of the kit editor's own; an object a node
 * carries (an image's caption, a node's state) is left behind, but a shape's
 * text, rebuilt by this same check as the paragraphs of plain words its own
 * editor holds; a style keeps only the type properties the editor writes; a
 * link goes where `sanitizeUrl` lets it; and a picture draws only from the
 * community's own uploads.
 */

import { sanitizeUrl } from "@/ui/lib/safeUrl";

import { SCENE_LIMITS } from "./sceneSpec";

/** The kit editor's own nodes (`documentExtension`), but the embeds of other
 *  sites, which would load them. */
const BLOCKS = [
  "paragraph",
  "title",
  "subtitle",
  "heading",
  "quote",
  "list",
  "listitem",
  "horizontalrule",
  "code",
  "image",
  "layout-container",
  "layout-item",
  "callout",
  "excalidraw",
  "table",
  "tablerow",
  "tablecell",
] as const;
const INLINES = [
  "text",
  "linebreak",
  "tab",
  "link",
  "autolink",
  "code-highlight",
  "emoji",
  "keyword",
  "status",
  "overflow",
  "shape",
] as const;
const NODE_TYPES = new Set<string>([...BLOCKS, ...INLINES]);
/** What may not sit directly in the root, which holds only blocks. */
const INLINE_TYPES = new Set<string>(INLINES);

/** The type properties the editor's own formatting writes into a style. */
const STYLE_PROPERTIES = new Set([
  "color",
  "background-color",
  "font-family",
  "font-size",
  "font-weight",
  "font-style",
  "text-decoration",
]);
const STYLE_VALUE = /^[\w\s#%.,'"()-]{1,100}$/;

/** An upload's stored path, as the server holds a page's pictures to. */
const UPLOAD_PATH = /^\/uploads\/\d+\/[\w.-]+$/;

/** Longest list a node's own value may be (a table's column widths). */
const MAX_LIST = 64;

export class RichDocError extends Error {}

const style = (value: string): string =>
  value
    .split(";")
    .map((declaration) => {
      const [property, ...rest] = declaration.split(":");
      const name = property.trim().toLowerCase();
      const setting = rest.join(":").trim();
      return STYLE_PROPERTIES.has(name) && STYLE_VALUE.test(setting) && !/url\(/i.test(setting)
        ? `${name}: ${setting};`
        : "";
    })
    .join("");

const isScalar = (value: unknown) =>
  typeof value === "string" ||
  typeof value === "boolean" ||
  value === null ||
  (typeof value === "number" && Number.isFinite(value));

interface Budget {
  nodes: number;
}

/** One node rebuilt, or `null` where it does not draw. */
const node = (raw: unknown, depth: number, budget: Budget): Record<string, unknown> | null => {
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) return null;
  if (++budget.nodes > SCENE_LIMITS.maxRichNodes || depth > SCENE_LIMITS.maxRichDepth) {
    throw new RichDocError();
  }
  const source = raw as Record<string, unknown>;
  const type = source.type;
  if (typeof type !== "string" || !NODE_TYPES.has(type)) return null;
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(source)) {
    if (key === "children" || key === "__proto__") continue;
    if (isScalar(value)) out[key] = value;
    else if (Array.isArray(value) && value.length <= MAX_LIST && value.every(isScalar)) {
      out[key] = [...value];
    }
  }
  if (typeof out.style === "string") out.style = style(out.style);
  if (typeof out.url === "string") {
    out.url = sanitizeUrl(out.url);
    out.rel = "noopener noreferrer";
    out.target = "_blank";
  }
  if (type === "image" && !(typeof out.src === "string" && UPLOAD_PATH.test(out.src))) {
    return null;
  }
  if ("original" in out) delete out.original;
  if (type === "shape") {
    const text = (source.textBody as { editorState?: { root?: { children?: unknown } } } | null)
      ?.editorState?.root?.children;
    out.textBody = { editorState: { root: shapeText(text, depth + 1, budget) } };
  }
  if (Array.isArray(source.children)) {
    out.children = source.children
      .map((child) => node(child, depth + 1, budget))
      .filter((child): child is Record<string, unknown> => child !== null);
  }
  return out;
};

/** A root holding `children`, rebuilt: only blocks sit in it. */
const rootOf = (children: unknown, depth: number, budget: Budget) => ({
  type: "root",
  version: 1,
  format: "",
  indent: 0,
  direction: null,
  children: (Array.isArray(children) ? children : [])
    .map((child) => node(child, depth, budget))
    .filter(
      (child): child is Record<string, unknown> =>
        child !== null && !INLINE_TYPES.has(child.type as string)
    ),
});

/** A shape's text, whose editor has paragraphs, line breaks and text alone:
 *  each block a paragraph of the words and breaks in it, a link's or a
 *  heading's among them. */
const shapeText = (children: unknown, depth: number, budget: Budget) => {
  const words = (rebuilt: Record<string, unknown>): Record<string, unknown>[] =>
    typeof rebuilt.text === "string"
      ? [{ ...rebuilt, type: "text" }]
      : rebuilt.type === "linebreak"
        ? [rebuilt]
        : ((rebuilt.children ?? []) as Record<string, unknown>[]).flatMap(words);
  const root = rootOf(children, depth, budget);
  return {
    ...root,
    children: root.children.map((block) => ({
      type: "paragraph",
      version: 1,
      format: "",
      indent: 0,
      direction: null,
      children: words(block),
    })),
  };
};

/**
 * The editor JSON a `rich` node draws, rebuilt; throws `RichDocError` past its
 * bounds. Nodes the kit's editor has none of are left out, with what they hold.
 */
export function parseRichDoc(raw: unknown): { root: Record<string, unknown> } {
  const root =
    typeof raw === "object" && raw !== null ? (raw as Record<string, unknown>).root : null;
  if (typeof root !== "object" || root === null || Array.isArray(root)) {
    throw new RichDocError();
  }
  return { root: rootOf((root as Record<string, unknown>).children, 1, { nodes: 0 }) };
}
