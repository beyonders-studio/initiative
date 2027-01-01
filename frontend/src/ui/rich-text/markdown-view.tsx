import {
  type AriaAttributes,
  createContext,
  type ReactNode,
  type Ref,
  type RefObject,
  useContext,
  useEffect,
  useImperativeHandle,
  useRef,
} from "react";
import { useTranslation } from "react-i18next";

import { host } from "@/ui/host";
import { cn } from "@/ui/lib/utils";
import type { RichTextHandle, RichTextPictures } from "@/ui/rich-text/rich-text";
import { Toggle } from "@/ui/toggle";

const BoxContext = createContext<RefObject<HTMLTextAreaElement | null>>({ current: null });

/** The box the Markdown is written in, for a plug-in of the Markdown view's. */
export const useMarkdownBox = () => useContext(BoxContext);

/** Turns the text into its Markdown, and back. */
export function MarkdownToggle({
  pressed,
  disabled,
  onPress,
}: {
  pressed: boolean;
  disabled: boolean;
  onPress: () => void;
}) {
  const { t } = useTranslation("editor");
  return (
    <Toggle
      size="sm"
      className="shrink-0"
      pressed={pressed}
      disabled={disabled}
      aria-label={t("richText.editMarkdown")}
      title={t("richText.editMarkdown")}
      onMouseDown={(event) => event.preventDefault()}
      onClick={onPress}
    >
      <svg
        aria-hidden
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth={2}
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <rect x="1" y="4" width="22" height="16" rx="2" />
        <path d="M5 15.5v-7l3.5 4 3.5-4v7M17.5 8.5v7M15 13l2.5 2.5L20 13" />
      </svg>
    </Toggle>
  );
}

const picturesIn = (files: FileList) =>
  Array.from(files).filter((file) => file.type.startsWith("image/"));

/** The text as its Markdown, to write in, with the button that leaves it. */
export function MarkdownView({
  handle,
  value,
  onChange,
  onKeyDown,
  onDone,
  busy,
  disabled,
  focus,
  pictures,
  placeholder,
  className,
  bar: controls,
  children,
  ...control
}: {
  handle?: Ref<RichTextHandle>;
  value: string;
  onChange?: (markdown: string) => void;
  onKeyDown?: (event: KeyboardEvent) => void;
  onDone: () => void;
  /** A picture is on its way into it. */
  busy: boolean;
  disabled: boolean;
  /** Take the keyboard as it opens. */
  focus: boolean;
  pictures?: RichTextPictures;
  placeholder?: string;
  className?: string;
  id?: string;
  bar?: ReactNode;
  children?: ReactNode;
} & Pick<AriaAttributes, "aria-label" | "aria-labelledby" | "aria-describedby" | "aria-invalid">) {
  const { t } = useTranslation("editor");
  const bar = useRef<HTMLDivElement>(null);
  const text = useRef<HTMLTextAreaElement>(null);
  const said = useRef(onChange);
  said.current = onChange;

  const insert = (markdown: string) => {
    const box = text.current;
    if (!box) return;
    box.setRangeText(markdown, box.selectionStart, box.selectionEnd, "end");
    said.current?.(box.value);
  };
  useImperativeHandle(handle, () => ({
    focus: () => text.current?.focus(),
    insert: (markdown) => {
      if (disabled) return;
      insert(markdown);
      text.current?.focus();
    },
  }));

  const focusing = useRef(focus);
  useEffect(() => {
    const box = text.current;
    if (!focusing.current || !box) return;
    focusing.current = false;
    box.focus();
    box.setSelectionRange(box.value.length, box.value.length);
  }, []);

  /** Whether `files` hold pictures, which then go in where the caret is. */
  const add = (files: FileList) => {
    const upload = pictures?.upload;
    const found = upload ? picturesIn(files) : [];
    for (const file of found) {
      const alt = file.name.replace(/\.[^.]+$/, "").replace(/[\\[\]*_`~<&]/g, "\\$&");
      upload?.(file).then(
        (address) => insert(`![${alt}](${address})`),
        (error: unknown) => host.toast.error(pictures?.failed?.(error) ?? t("pictureNotAdded"))
      );
    }
    return found.length > 0;
  };

  return (
    <>
      <div
        ref={bar}
        className="flex items-center gap-1 border-b p-1"
        onKeyDown={(event) => {
          if (event.key !== "Escape") return;
          event.preventDefault();
          text.current?.focus();
        }}
      >
        <span aria-hidden className="me-auto px-2 text-muted-foreground text-xs">
          Markdown
        </span>
        {controls}
        <MarkdownToggle pressed disabled={disabled || busy} onPress={onDone} />
      </div>
      <textarea
        {...control}
        ref={text}
        value={value}
        disabled={disabled}
        placeholder={placeholder}
        spellCheck
        className={cn(
          "field-sizing-content block max-h-96 min-h-20 w-full resize-y bg-transparent px-3 py-2 font-mono outline-none placeholder:text-muted-foreground",
          className
        )}
        onChange={(event) => onChange?.(event.target.value)}
        onKeyDown={(event) => {
          if (event.altKey && event.key === "F10") {
            event.preventDefault();
            bar.current?.querySelector<HTMLElement>("button:not(:disabled)")?.focus();
            return;
          }
          onKeyDown?.(event.nativeEvent);
        }}
        onPaste={(event) => {
          if (add(event.clipboardData.files)) event.preventDefault();
        }}
        onDrop={(event) => {
          if (add(event.dataTransfer.files)) event.preventDefault();
        }}
      />
      <BoxContext value={text}>{children}</BoxContext>
    </>
  );
}
