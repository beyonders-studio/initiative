import { $isCodeNode } from "@lexical/code";
import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { useNavigate } from "@tanstack/react-router";
import {
  $getSelection,
  $insertNodes,
  $isRangeSelection,
  CLICK_COMMAND,
  COMMAND_PRIORITY_LOW,
  type LexicalNode,
} from "lexical";
import { useEffect, useRef } from "react";

import { $createEntityMentionNode } from "@/components/editor/nodes/entity-mention-node";
import { $createMentionNode } from "@/components/editor/nodes/mention-node";
import {
  $createReferenceEmbedNode,
  $placeEmbed,
} from "@/components/editor/nodes/reference-embed-node";
import { writtenEmbed } from "@/components/editor/transformers/markdown-embed-transformer";
import {
  writtenPerson,
  writtenReference,
} from "@/components/editor/transformers/markdown-reference-transformers";
import {
  type Mention,
  MentionPicker,
  type MentionPlace,
} from "@/components/mentions/MentionPicker";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { communityPath } from "@/lib/communityUrl";
import { entityRefTypeFor } from "@/lib/entityResolver";
import { entityRefRoute } from "@/lib/tools";
import { $isMarkdownSource } from "@/ui/editor/plugins/actions/markdown-toggle-plugin";

const $isSource = (block: LexicalNode) => $isCodeNode(block) && $isMarkdownSource();

/** A mention as a document has it: a chip in the sentence, an embed on a line
 *  of its own, or in the Markdown source, what either is written as. */
const $write = (mention: Mention, { raw, embed }: MentionPlace) => {
  if (raw) {
    const selection = $getSelection();
    if (!$isRangeSelection(selection)) return;
    const reference = embed ? writtenEmbed : writtenReference;
    selection.insertText(
      mention.user
        ? writtenPerson("", mention.id)
        : reference(`${mention.type}:${mention.id}`, mention.name)
    );
    return;
  }
  const chip = mention.user
    ? $createMentionNode(mention.name, mention.id)
    : $createEntityMentionNode(mention.type, mention.id, mention.name);
  $insertNodes([chip]);
  if (embed && !mention.user) {
    $placeEmbed(chip, $createReferenceEmbedNode(mention.type, mention.id, mention.name));
    return;
  }
  // A chip has no text to put a caret in, so the caret goes after it, which
  // is where the writer was going to type anyway.
  chip.selectNext();
};

/**
 * `@`, `#`, `[[` and `![[` in a document, offering what is in its initiative:
 * the picker comments have.
 */
export function MentionsPlugin({
  initiativeId,
  subject,
  things,
}: {
  /** Initiative the document belongs to: what a mention may reach. */
  initiativeId: number | null;
  /** The thing being written in, as a reference (`file:12`). */
  subject?: string | null;
  /** Whether `#` is offered: in prose only. */
  things: boolean;
}) {
  const [editor] = useLexicalComposerContext();
  const navigate = useNavigate();
  const communityId = useActiveCommunityId();
  const box = useRef<HTMLDivElement>(null);

  // A mention names a thing; clicking it opens that thing. The address of an
  // entity includes its initiative, which a mention does not carry, so this
  // goes through the `/go` resolver like every other bare-id link.
  useEffect(() => {
    if (!things) return;
    return editor.registerCommand(
      CLICK_COMMAND,
      (event: MouseEvent) => {
        const target = event.target as HTMLElement | null;
        const type = target?.getAttribute("data-lexical-entity-mention");
        const id = Number(target?.getAttribute("data-entity-id"));
        if (!type || !Number.isFinite(id)) return false;
        const refType = entityRefTypeFor(type);
        if (!refType) return false;
        event.preventDefault();
        void navigate({ to: communityPath(communityId, entityRefRoute(refType, id)) });
        return true;
      },
      COMMAND_PRIORITY_LOW
    );
  }, [editor, navigate, communityId, things]);

  if (!initiativeId) return null;

  return (
    // No height of its own, so it is over none of the text.
    <div ref={box} className="absolute inset-x-0 top-0 z-50">
      <MentionPicker
        initiativeId={initiativeId}
        subject={subject}
        box={box}
        $isSource={$isSource}
        $write={$write}
        things={things}
        embeds
      />
    </div>
  );
}
