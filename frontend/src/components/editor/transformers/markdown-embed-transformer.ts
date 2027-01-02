import type { ElementTransformer } from "@lexical/markdown";

import {
  $createReferenceEmbedNode,
  $isReferenceEmbedNode,
  ReferenceEmbedNode,
} from "@/components/editor/nodes/reference-embed-node";
import { storedEntityType } from "@/lib/smartChips";

import { writtenReference } from "./markdown-reference-transformers";

/** An embed in Markdown, `ref` being `task:12`: the link with a `!`. */
export const writtenEmbed = (ref: string, name: string) => `!${writtenReference(ref, name)}`;

/**
 * `![[ ]]` in markdown: the embed with the reference it names ahead of a `|`
 * and the name it had after — `![[task:12|Roll call]]`. The name is what a
 * reader of the raw text sees; the reference is what comes back live. An
 * embed of a filter names no one thing, so it is written as its label.
 */
export const EMBED: ElementTransformer = {
  dependencies: [ReferenceEmbedNode],
  export: (node) => {
    if (!$isReferenceEmbedNode(node)) return null;
    if (node.getQuery()) return node.getTextContent();
    return writtenEmbed(`${node.getEntityType()}:${node.getEntityId()}`, node.getTextContent());
  },
  regExp: /^!\[\[([a-z_][a-z0-9_]*(?:\.[a-z0-9]+)?):(\d+)(?:\|([^\]]*))?\]\]\s?$/,
  replace: (parentNode, _children, match) => {
    const [, entityType, entityId, name] = match;
    const kind = storedEntityType(entityType);
    if (!kind) return false;
    parentNode.replace($createReferenceEmbedNode(kind, Number(entityId), name ?? ""));
  },
  type: "element",
};
