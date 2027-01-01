import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { ContentEditable } from "@lexical/react/LexicalContentEditable";
import { LexicalExtensionComposer } from "@lexical/react/LexicalExtensionComposer";
import { CLEAR_HISTORY_COMMAND, HISTORY_MERGE_TAG, type LexicalEditor } from "lexical";
import { useEffect, useEffectEvent, useMemo, useRef, useState } from "react";

import { useFieldControl } from "@/ui/field";
import { host } from "@/ui/host";
import { BLOCKED_URL, sanitizeUrl } from "@/ui/lib/safeUrl";
import { cn } from "@/ui/lib/utils";
import { inText, richTextExtension } from "@/ui/rich-text/extension";
import { type Reading, RICH_TEXT_FORMATS, RichTextDocument } from "@/ui/rich-text/markdown";
import type { RichTextProps } from "@/ui/rich-text/rich-text";
import { RichTextToolbar } from "@/ui/rich-text/toolbar";

const SHOWN = "rich-text-shown";

/** Keeps the editor to `value`, and says what is written in it. */
function Sync({
  document,
  value,
  onChange,
}: {
  document: RichTextDocument;
  value: string;
  onChange?: (markdown: string) => void;
}) {
  const [editor] = useLexicalComposerContext();
  // What the two last agreed on: shown from outside, or said from in here.
  const agreed = useRef(value);
  const changed = useEffectEvent((markdown: string) => onChange?.(markdown));

  useEffect(() => {
    editor.read(() => document.$settle());
    return editor.registerUpdateListener(({ editorState, dirtyElements, dirtyLeaves, tags }) => {
      if (tags.has(SHOWN) || (!dirtyElements.size && !dirtyLeaves.size)) return;
      const markdown = editorState.read(() => document.$read());
      if (markdown === agreed.current) return;
      agreed.current = markdown;
      changed(markdown);
    });
  }, [editor, document]);

  useEffect(() => {
    if (value === agreed.current) return;
    agreed.current = value;
    editor.update(() => document.$show(value), {
      discrete: true,
      tag: [SHOWN, HISTORY_MERGE_TAG],
    });
    editor.read(() => document.$settle());
    editor.dispatchCommand(CLEAR_HISTORY_COMMAND, undefined);
  }, [editor, document, value]);

  return null;
}

/** Names the text by the `<label>` for its id, as a form's own control is:
 *  the label names it, and pressing the label goes to it. */
const useLabelled = (id: string | undefined, editor: LexicalEditor, named: boolean) => {
  const [label, setLabel] = useState<string>();
  useEffect(() => {
    const element = id && !named ? document.querySelector(`label[for="${CSS.escape(id)}"]`) : null;
    if (!element) return;
    element.id ||= `${id}-label`;
    setLabel(element.id);
    const focus = () => editor.focus();
    element.addEventListener("click", focus);
    return () => element.removeEventListener("click", focus);
  }, [id, editor, named]);
  return label;
};

function Text({
  readOnly = false,
  singleLine = false,
  placeholder,
  autoFocus,
  className,
  ...aria
}: Pick<
  RichTextProps,
  | "id"
  | "readOnly"
  | "singleLine"
  | "placeholder"
  | "autoFocus"
  | "className"
  | "aria-label"
  | "aria-labelledby"
  | "aria-describedby"
  | "aria-invalid"
>) {
  const [editor] = useLexicalComposerContext();
  const named = Boolean(aria["aria-label"] || aria["aria-labelledby"]);
  const label = useLabelled(aria.id, editor, named);

  useEffect(() => editor.setEditable(!readOnly), [editor, readOnly]);
  // Only as it opens.
  const focusing = useRef(autoFocus && !readOnly);
  useEffect(() => {
    if (focusing.current) editor.focus();
    focusing.current = false;
  }, [editor]);

  const shared = {
    id: aria.id,
    className: cn(
      "wrap-anywhere outline-none",
      !readOnly && "px-3 py-2",
      !readOnly && !singleLine && "max-h-96 min-h-20 overflow-y-auto",
      className
    ),
    "aria-describedby": aria["aria-describedby"],
    "aria-label": aria["aria-label"],
    "aria-labelledby": aria["aria-labelledby"] ?? label,
  };
  return (
    <div
      className="relative"
      onClick={(event) => {
        // Being read, a link opens away from the page; being written, it is text.
        const link = (event.target as HTMLElement).closest("a");
        if (!link) return;
        event.preventDefault();
        const url = sanitizeUrl(link.getAttribute("href") ?? "");
        if (readOnly && url !== BLOCKED_URL) host.openExternal(url);
      }}
    >
      {readOnly ? (
        <ContentEditable {...shared} role={named || label ? "group" : undefined} />
      ) : (
        <ContentEditable
          {...shared}
          role="textbox"
          aria-multiline={!singleLine}
          aria-invalid={aria["aria-invalid"] ? true : undefined}
          aria-placeholder={placeholder ?? ""}
          placeholder={
            <div className="pointer-events-none absolute top-0 left-0 select-none px-3 py-2 text-muted-foreground">
              {placeholder}
            </div>
          }
        />
      )}
    </div>
  );
}

/** The editor itself. `RichText` loads it. */
export default function RichTextEditor({
  value,
  onChange,
  onBlur,
  readOnly = false,
  formats = RICH_TEXT_FORMATS,
  singleLine = false,
  placeholder,
  autoFocus,
  className,
  extension,
  transformers,
  children,
  ...own
}: RichTextProps) {
  const control = useFieldControl(own);
  // An editor has its nodes from when it is made: other formats make another.
  const offered = RICH_TEXT_FORMATS.filter((format) => formats.includes(format)).join(" ");
  const first = useRef({ value, readOnly, extension, transformers });
  const shown = useRef(value);
  shown.current = value;
  const made = useMemo(() => {
    const { readOnly, extension, transformers = [] } = first.current;
    const held = new Set(RICH_TEXT_FORMATS.filter((each) => offered.split(" ").includes(each)));
    const reading: Reading = {
      formats: held,
      transformers,
      safe: (url) => sanitizeUrl(url) !== BLOCKED_URL,
    };
    const document = new RichTextDocument(reading);
    return {
      formats: held,
      document,
      extension: richTextExtension({
        document,
        markdown: shown.current,
        reading,
        singleLine,
        editable: !readOnly,
        extension,
      }),
    };
  }, [offered, singleLine]);
  const menu = useRef(false);

  return (
    <div
      data-slot="rich-text"
      className={cn(
        "text-base sm:text-sm",
        !readOnly && [
          "rounded-md border border-input shadow-sm focus-within:ring-1 focus-within:ring-ring",
          control["aria-invalid"] && "border-destructive ring-destructive",
        ]
      )}
      onBlur={(event) => {
        // Moving between the text, its toolbar and its menus stays in it.
        if (menu.current || event.currentTarget.contains(event.relatedTarget)) return;
        onBlur?.();
      }}
      onKeyDown={(event) => {
        // Escape in a control goes back to the text; only there is it the host's.
        if (event.key === "Escape" && !inText(event.target)) event.stopPropagation();
      }}
    >
      <LexicalExtensionComposer
        key={`${offered} ${singleLine}`}
        extension={made.extension}
        contentEditable={null}
      >
        {!readOnly && made.formats.size > 0 && (
          <RichTextToolbar
            formats={made.formats}
            onMenu={(open) => {
              menu.current = open;
            }}
          />
        )}
        <Text
          {...own}
          {...control}
          readOnly={readOnly}
          singleLine={singleLine}
          placeholder={placeholder}
          autoFocus={autoFocus}
          className={className}
        />
        <Sync document={made.document} value={value} onChange={onChange} />
        {children}
      </LexicalExtensionComposer>
    </div>
  );
}
