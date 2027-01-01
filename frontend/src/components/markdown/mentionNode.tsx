import type { TextMatchTransformer } from "@lexical/markdown";
import {
  $create,
  $getState,
  $isTextNode,
  $setState,
  createState,
  DecoratorNode,
  defineExtension,
} from "lexical";
import type { ComponentProps, ReactNode } from "react";

import { PlainMentionSpan } from "@/components/comments/MentionSpan";
import { TRIGGER_WORD, typeForTrigger } from "@/lib/mentions";

const LABEL = "((?:\\\\.|[^\\]\\\\\\n])*)";
/** A mention as it is stored: `@[](4)`, `@[Ada]()` for somebody with no
 *  account, `#task[Title](3)`. */
const WRITTEN = `(?:@\\[${LABEL}\\]\\((\\d*)\\)|#(${TRIGGER_WORD})\\[${LABEL}\\]\\((\\d+)\\))`;
/** Only at a word boundary, as it is read (`remarkMentions`). */
const MENTION = new RegExp(`(?<![^\\s([{*_~])${WRITTEN}`);

const read = (written: string) => {
  const [, person, personId, word, title, id] = new RegExp(`^${WRITTEN}$`).exec(written) ?? [];
  const type = word === undefined ? "user" : typeForTrigger(word);
  const label = (person ?? title ?? "").replace(/\\([!-/:-@[-`{-~])/g, "$1");
  // A thing with no name isn't a mention of it.
  return type && (type === "user" || label) ? { type, id: personId ?? id, label } : null;
};

const writtenState = createState("written", {
  parse: (value) => (typeof value === "string" && read(value) ? value : ""),
});

/** A person or a thing named in the text: a chip, kept as it was written. */
class MentionNode extends DecoratorNode<ReactNode> {
  $config() {
    return this.config("rich-text-mention", {
      extends: DecoratorNode,
      stateConfigs: [{ flat: true, stateConfig: writtenState }],
    });
  }
  createDOM() {
    return document.createElement("span");
  }
  updateDOM() {
    return false;
  }
  isInline() {
    return true;
  }
  getTextContent() {
    return $getState(this, writtenState);
  }
  decorate() {
    const mention = read($getState(this, writtenState));
    if (!mention) return null;
    const data = {
      "data-mention-type": mention.type,
      "data-mention-id": mention.id,
      "data-mention-label": mention.label,
    } as ComponentProps<typeof PlainMentionSpan>;
    return <PlainMentionSpan {...data} />;
  }
}

export const $createMentionNode = (written: string) =>
  $setState($create(MentionNode), writtenState, written);

export const mentionExtension = defineExtension({
  name: "@initiative/mentions",
  nodes: () => [MentionNode],
});

/** How a mention is written: to the letter as it was. */
export const mentionTransformer: TextMatchTransformer = {
  type: "text-match",
  dependencies: [MentionNode],
  importRegExp: MENTION,
  regExp: new RegExp(`${MENTION.source}$`),
  trigger: ")",
  replace: (node, [written]) => {
    if (read(written)) node.replace($createMentionNode(written));
  },
  export: (node) => {
    if (!(node instanceof MentionNode)) return null;
    const written = $getState(node, writtenState);
    // Against a word it would read as a link, not a mention.
    const before = node.getPreviousSibling();
    return $isTextNode(before) && /[^\s([{]$/.test(before.getTextContent())
      ? ` ${written}`
      : written;
  },
};
