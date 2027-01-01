import { $createTextNode, $getSelection, $insertNodes } from "lexical";
import { FolderOpen, TextSearch } from "lucide-react";
import {
  Suspense,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import { CommentReferences } from "@/components/comments/CommentReferences";
import { LogoOutlineIcon } from "@/components/icons/LogoIcon";
import {
  type Mention,
  MentionPicker,
  type MentionPickerHandle,
  type MentionPlace,
} from "@/components/mentions/MentionPicker";
import { useMentionPickers } from "@/components/mentions/pickers";
import { ImageChooserDialog } from "@/components/tools/files/ImageChooser";
import { useMentionedPeople } from "@/hooks/useMentionedPeople";
import { useStoredOpen } from "@/hooks/useStoredOpen";
import {
  collectCommentReferences,
  withMentionNames,
  withoutMentionNames,
} from "@/lib/commentReferences";
import { getErrorMessage } from "@/lib/errorMessage";
import { imageMarkdown } from "@/lib/markdownEditing";
import { entityMentionSyntax, userMentionSyntax } from "@/lib/mentions";
import { FACES, isStoredUpload } from "@/lib/remarkProse";
import { resolveUploadUrl } from "@/lib/uploadUrl";
import { getUserDisplayName } from "@/lib/userDisplay";
import { cn } from "@/ui/lib/utils";
import { MORE_FORMATS, RICH_TEXT_FORMATS } from "@/ui/rich-text/markdown";
import type { RichTextHandle } from "@/ui/rich-text/rich-text";
import RichTextEditor from "@/ui/rich-text/rich-text-editor";
import { $isMarkdownNode } from "@/ui/rich-text/source";
import { Toggle } from "@/ui/toggle";

import type { MentionComposerProps } from "./MentionComposer";
import { $createMentionNode, mentionExtension, mentionTransformer } from "./mentionNode";

const FORMATS = [...RICH_TEXT_FORMATS, ...MORE_FORMATS];
const TRANSFORMERS = [mentionTransformer];

/** The editor itself. `MentionComposer` loads it. */
export default function MentionEditor({
  value,
  onChange,
  initiativeId,
  subject,
  onUploadImage,
  onUploading,
  onKeyDown,
  compact = false,
  className,
  ref,
  ...props
}: MentionComposerProps) {
  const { t } = useTranslation(["comments", "common"]);
  const contents = useMemo(() => [value], [value]);
  const box = useRef<HTMLDivElement>(null);
  const picker = useRef<MentionPickerHandle>(null);
  const pickers = useMentionPickers();
  // Whether the Markdown view has the picker too, where `@` and `#` may be
  // only that.
  const [suggests, setSuggests] = useStoredOpen("initiative-markdown-view", "mentions", true);
  // The Markdown says who a mention is of, which is kept without a name.
  const mentioned = useMemo(() => collectCommentReferences(contents).userIds, [contents]);
  const people = useMentionedPeople(mentioned);
  const named = useRef(new Map<number, string>());
  const show = useCallback(
    (markdown: string) =>
      withMentionNames(markdown, (id) => {
        const person = people.get(id);
        const name = person && getUserDisplayName(person);
        if (name) named.current.set(id, name);
        return name;
      }),
    [people]
  );
  /** A mention is written as it is stored, and with a space after it. */
  const $writeMention = (mention: Mention, { raw, spaced }: MentionPlace) => {
    const after = spaced ? "" : " ";
    // Stored without a name, which is only ever read: as Markdown is, here.
    if (raw && mention.user) named.current.set(mention.id, mention.name);
    const written = mention.user
      ? userMentionSyntax(raw ? mention.name : "", mention.id)
      : entityMentionSyntax(mention.type, mention.name, mention.id);
    if (raw) $getSelection()?.insertText(written + after);
    else $insertNodes([$createMentionNode(written), ...(after ? [$createTextNode(after)] : [])]);
  };
  const text = useRef<RichTextHandle>(null);
  const [uploads, setUploads] = useState(0);
  const [choosing, setChoosing] = useState(false);
  useImperativeHandle(ref, () => ({
    focus: () => text.current?.focus(),
    insert: (markdown) => text.current?.insert(markdown),
  }));
  useEffect(() => {
    if (!uploads) return;
    onUploading?.(true);
    // Closed on the way, it has nothing left to wait for.
    return () => onUploading?.(false);
  }, [uploads, onUploading]);

  return (
    <CommentReferences contents={contents}>
      <div ref={box} className="relative">
        <RichTextEditor
          {...props}
          ref={text}
          value={value}
          onChange={onChange}
          formats={FORMATS}
          plain={FACES}
          pasteMarkdown
          markdownView={{
            bar: (
              <Toggle
                size="sm"
                pressed={suggests}
                disabled={props.disabled}
                aria-label={t("mentionPicker")}
                title={t("mentionPicker")}
                onMouseDown={(event) => event.preventDefault()}
                onPressedChange={setSuggests}
              >
                <TextSearch aria-hidden />
              </Toggle>
            ),
            show,
            read: (shown) => withoutMentionNames(shown, (id) => named.current.get(id)),
          }}
          className={cn(compact ? "min-h-14" : "min-h-24", className)}
          extension={mentionExtension}
          transformers={TRANSFORMERS}
          pictures={{
            show: (address) =>
              isStoredUpload(address) ? (resolveUploadUrl(address, "display") ?? address) : null,
            upload: (file) => {
              setUploads((count) => count + 1);
              return onUploadImage(file).finally(() => setUploads((count) => count - 1));
            },
            failed: (error) => getErrorMessage(error, "common:markdownEditor.imageUploadFailed"),
            choices:
              initiativeId > 0
                ? [
                    {
                      id: "files",
                      label: t("common:markdownEditor.imageFromFiles"),
                      icon: FolderOpen,
                      onSelect: () => setChoosing(true),
                    },
                  ]
                : undefined,
          }}
          tools={[
            {
              id: "initiative",
              label: t("insertFromInitiative"),
              icon: LogoOutlineIcon,
              choices: pickers.map(({ id, trigger, label, Icon }) => ({
                id,
                label,
                icon: Icon,
                onSelect: () => picker.current?.ask(trigger),
              })),
            },
          ]}
          onKeyDown={(event) => {
            const open = picker.current;
            if (!open?.open) {
              onKeyDown?.(event);
              return;
            }
            if (event.key === "Escape") open.close();
            // Nothing is sent from under a half-typed mention.
            if (
              event.key === "Escape" ||
              (event.key === "Enter" && (event.ctrlKey || event.metaKey))
            )
              event.preventDefault();
          }}
        >
          <MentionPicker
            ref={picker}
            initiativeId={initiativeId}
            subject={subject}
            box={box}
            suggests={suggests}
            $isSource={$isMarkdownNode}
            $write={$writeMention}
          />
        </RichTextEditor>
      </div>
      {/* On its own, so that loading it doesn't take the text away. */}
      <Suspense fallback={null}>
        {initiativeId > 0 && (
          <ImageChooserDialog
            open={choosing}
            onOpenChange={setChoosing}
            initiativeId={initiativeId}
            onPick={(image) => text.current?.insert(imageMarkdown(image.name, image.src))}
          />
        )}
      </Suspense>
    </CommentReferences>
  );
}
