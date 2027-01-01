import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { ContentEditable } from "@lexical/react/LexicalContentEditable";
import { LexicalExtensionComposer } from "@lexical/react/LexicalExtensionComposer";
import {
  CLEAR_HISTORY_COMMAND,
  COMMAND_PRIORITY_CRITICAL,
  defineExtension,
  HISTORY_MERGE_TAG,
  KEY_DOWN_COMMAND,
  type LexicalEditor,
} from "lexical";
import {
  type Ref,
  useEffect,
  useEffectEvent,
  useId,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import { useFieldControl } from "@/ui/field";
import { host } from "@/ui/host";
import { BLOCKED_URL, sanitizeUrl } from "@/ui/lib/safeUrl";
import { cn } from "@/ui/lib/utils";
import { $insertMarkdown, inText, richTextExtension } from "@/ui/rich-text/extension";
import {
  MORE_FORMATS,
  type Reading,
  RICH_TEXT_FORMATS,
  RichTextDocument,
} from "@/ui/rich-text/markdown";
import { MarkdownToggle } from "@/ui/rich-text/markdown-toggle";
import {
  Pictures,
  PicturesContext,
  pictureExtension,
  pictureTransformer,
  withPictures,
} from "@/ui/rich-text/picture";
import type { RichTextHandle, RichTextProps } from "@/ui/rich-text/rich-text";
import { RichTextToolbar } from "@/ui/rich-text/toolbar";

const SHOWN = "rich-text-shown";

/** Keeps the editor to `value`, and says what is written in it. */
function Sync({
  document,
  value,
  onChange,
  written,
  show,
}: {
  document: RichTextDocument;
  value: string;
  onChange?: (markdown: string) => void;
  /** Whether its Markdown is what is written in. */
  written: boolean;
  /** How that is shown. */
  show?: (markdown: string) => string;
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

  useEffect(() => {
    if (document.isRaw === written) return;
    editor.update(() => document.$turn(written), {
      discrete: true,
      tag: [SHOWN, HISTORY_MERGE_TAG],
    });
    editor.read(() => document.$settle());
    editor.dispatchCommand(CLEAR_HISTORY_COMMAND, undefined);
    // The keyboard goes along.
    editor.focus(undefined, { defaultSelection: "rootEnd" });
  }, [editor, document, written]);

  // Another `show` is what shows it again.
  useEffect(() => {
    if (!document.isRaw) return;
    editor.update(() => document.$showAgain(), { tag: [SHOWN, HISTORY_MERGE_TAG] });
  }, [editor, document, show]);

  return null;
}

/** What the app does to the editor, and the keys it hears first. */
function Host({
  handle,
  reading,
  onKeyDown,
}: {
  handle?: Ref<RichTextHandle>;
  reading: Reading;
  onKeyDown?: (event: KeyboardEvent) => void;
}) {
  const [editor] = useLexicalComposerContext();
  useImperativeHandle(
    handle,
    () => ({
      focus: () => editor.focus(),
      insert: (markdown) => {
        if (!editor.isEditable()) return;
        editor.update(() => $insertMarkdown(markdown, reading));
        editor.focus();
      },
    }),
    [editor, reading]
  );
  const heard = useEffectEvent((event: KeyboardEvent) => onKeyDown?.(event));
  useEffect(
    () =>
      editor.registerCommand(
        KEY_DOWN_COMMAND,
        (event) => {
          // Escape on a box to tick goes back to the text.
          if (event.key === "Escape" && event.target !== editor.getRootElement()) return false;
          heard(event);
          return event.defaultPrevented;
        },
        COMMAND_PRIORITY_CRITICAL
      ),
    [editor]
  );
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
  disabled = false,
  singleLine = false,
  placeholder,
  autoFocus,
  className,
  ...aria
}: Pick<
  RichTextProps,
  | "id"
  | "readOnly"
  | "disabled"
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

  useEffect(() => editor.setEditable(!readOnly && !disabled), [editor, readOnly, disabled]);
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
          aria-disabled={disabled || undefined}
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
  disabled = false,
  formats = RICH_TEXT_FORMATS,
  singleLine = false,
  pictures,
  tools,
  plain,
  pasteMarkdown,
  maxLength,
  markdownView = false,
  onKeyDown,
  ref,
  placeholder,
  autoFocus,
  className,
  extension,
  transformers,
  children,
  ...own
}: RichTextProps) {
  const { t } = useTranslation("editor");
  const over = maxLength === undefined ? 0 : Math.max(0, value.length - maxLength);
  const overId = useId();
  const field = useFieldControl(own);
  const control = over
    ? {
        ...field,
        "aria-invalid": true,
        "aria-describedby": [field["aria-describedby"], overId].filter(Boolean).join(" "),
      }
    : field;
  // An editor has its nodes from when it is made: other formats make another.
  const offered = [...RICH_TEXT_FORMATS, ...MORE_FORMATS]
    .filter((format) => formats.includes(format))
    .join(" ");
  const first = useRef({
    editable: !readOnly && !disabled,
    extension,
    transformers,
    plain,
    pasteMarkdown,
    pictured: pictures !== undefined,
  });
  const shown = useRef(value);
  shown.current = value;
  // Whether its Markdown is what is written in.
  const [raw, setRaw] = useState(false);
  const turnable = Boolean(markdownView) && !readOnly && !singleLine;
  const written = raw && turnable;
  const view = typeof markdownView === "object" ? markdownView : undefined;
  const latest = useRef({ view, written });
  latest.current = { view, written };
  // A picture on its way has its place in the view it was put in.
  const [arriving, setArriving] = useState(0);
  const upload = pictures?.upload;
  const counted = pictures && {
    ...pictures,
    upload:
      upload &&
      ((file: File) => {
        setArriving((count) => count + 1);
        return upload(file).finally(() => setArriving((count) => count - 1));
      }),
  };
  const made = useMemo(() => {
    const {
      editable,
      extension,
      transformers = [],
      plain,
      pasteMarkdown,
      pictured,
    } = first.current;
    const safe = (url: string) => sanitizeUrl(url) !== BLOCKED_URL;
    const reading: Reading = {
      formats: new Set(
        [...RICH_TEXT_FORMATS, ...MORE_FORMATS].filter((each) => offered.split(" ").includes(each))
      ),
      transformers: pictured ? [...transformers, pictureTransformer(safe)] : transformers,
      safe,
      plain,
    };
    const document = new RichTextDocument(reading, latest.current.written, {
      show: (markdown) => latest.current.view?.show?.(markdown) ?? markdown,
      read: (shown) => {
        const text = withPictures(shown);
        return latest.current.view?.read?.(text) ?? text;
      },
    });
    const more = [...(extension ? [extension] : []), ...(pictured ? [pictureExtension] : [])];
    return {
      reading,
      document,
      extension: richTextExtension({
        document,
        markdown: shown.current,
        reading,
        singleLine,
        editable,
        extension:
          more.length > 1
            ? defineExtension({ name: "@initiative/rich-text/app", dependencies: more })
            : more[0],
        pasteMarkdown,
      }),
    };
  }, [offered, singleLine]);
  const menus = useRef(0);

  return (
    <PicturesContext value={counted}>
      <div
        data-slot="rich-text"
        className={cn(
          "text-base sm:text-sm",
          !readOnly && [
            "rounded-md border border-input shadow-sm focus-within:ring-1 focus-within:ring-ring",
            control["aria-invalid"] && "border-destructive ring-destructive",
            disabled && "opacity-60",
          ]
        )}
        onBlur={(event) => {
          // Moving between the text, its toolbar and its menus stays in it.
          if (menus.current || event.currentTarget.contains(event.relatedTarget)) return;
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
          {!readOnly && (made.reading.formats.size > 0 || tools || pictures || turnable) && (
            <RichTextToolbar
              formats={made.reading.formats}
              tools={tools}
              disabled={disabled}
              trailing={
                turnable && (
                  <>
                    {written && view?.bar}
                    <MarkdownToggle
                      pressed={written}
                      disabled={disabled || arriving > 0}
                      onPress={() => setRaw(!raw)}
                    />
                  </>
                )
              }
              onMenu={(open) => {
                menus.current = Math.max(0, menus.current + (open ? 1 : -1));
              }}
            />
          )}
          <Text
            {...own}
            {...control}
            readOnly={readOnly}
            disabled={disabled}
            singleLine={singleLine}
            placeholder={placeholder}
            autoFocus={autoFocus}
            className={className}
          />
          {over > 0 && (
            <p id={overId} role="status" className="px-3 pb-2 text-destructive text-xs">
              {t("richText.tooLong", { count: over })}
            </p>
          )}
          {pictures && !readOnly && <Pictures />}
          <Sync
            document={made.document}
            value={value}
            onChange={onChange}
            written={written}
            show={view?.show}
          />
          <Host handle={ref} reading={made.reading} onKeyDown={onKeyDown} />
          {children}
        </LexicalExtensionComposer>
      </div>
    </PicturesContext>
  );
}
