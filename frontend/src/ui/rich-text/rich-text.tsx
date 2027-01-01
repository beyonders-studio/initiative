import type { TextMatchTransformer } from "@lexical/markdown";
import type { AnyLexicalExtension } from "lexical";
import {
  type AriaAttributes,
  type ComponentType,
  lazy,
  type ReactNode,
  type Ref,
  Suspense,
  type SVGProps,
} from "react";

import { cn } from "@/ui/lib/utils";
import type { RichTextFormat } from "@/ui/rich-text/markdown";
import { Skeleton } from "@/ui/skeleton";

export type { RichTextFormat } from "@/ui/rich-text/markdown";

/** One thing a tool of the app's does. */
export interface RichTextChoice {
  id: string;
  label: string;
  icon: ComponentType<SVGProps<SVGSVGElement>>;
  onSelect: () => void;
}

/** A button of the app's in the toolbar: one that does a thing, or opens a
 *  menu of `choices`. */
export interface RichTextTool extends Omit<RichTextChoice, "onSelect"> {
  onSelect?: () => void;
  choices?: readonly RichTextChoice[];
}

/** What the app adds to the text's Markdown view. */
export interface RichTextMarkdownView {
  /** Controls at the end of the toolbar, while it is open. */
  bar?: ReactNode;
  /** How it shows the Markdown: with a name where only a person's number is
   *  kept, say. Another function shows it again, where nobody has written. */
  show?: (markdown: string) => string;
  /** The Markdown for what it shows: `show`, the other way. */
  read?: (shown: string) => string;
}

export interface RichTextPictures {
  /** What draws the picture at an address; null for one shown by its name,
   *  and never fetched. */
  show: (address: string) => string | null;
  /** Keeps a picture pasted, dropped or chosen and says its address. Without
   *  it no picture can be added. */
  upload?: (file: File) => Promise<string>;
  /** What to say where one couldn't be kept. */
  failed?: (error: unknown) => string;
  /** Other places to take one from, beside the device: each puts it in with
   *  `insert`. */
  choices?: readonly RichTextChoice[];
}

/** What the app can do to an editor, from `ref`. */
export interface RichTextHandle {
  focus: () => void;
  /** Put Markdown in where the caret is, or last where it has been nowhere. */
  insert: (markdown: string) => void;
}

export interface RichTextProps
  extends Pick<
    AriaAttributes,
    "aria-label" | "aria-labelledby" | "aria-describedby" | "aria-invalid"
  > {
  /** The text, as Markdown. Another value than the last one said replaces
   *  what is in the editor. */
  value: string;
  /** What is written, as Markdown, at each change to what it says. Opening
   *  a value, moving in it and leaving it say nothing. */
  onChange?: (markdown: string) => void;
  /** Focus left the text and its toolbar, menus and link form. */
  onBlur?: () => void;
  /** Read, with no toolbar and no box around it. */
  readOnly?: boolean;
  /** Shown as it is, and not to be changed for now. */
  disabled?: boolean;
  /** What can be written, and is kept of what is pasted: `RICH_TEXT_FORMATS`
   *  (bold, italic, links, headings and flat lists) unless given. Strikethrough,
   *  code, quotes, checklists, lists in lists, tables and bare addresses as
   *  links (`MORE_FORMATS`) have to be asked for. Read when the editor is made, as
   *  `singleLine` is; others make it again. */
  formats?: readonly RichTextFormat[];
  /** One line: Enter adds none, and pasted lines are joined. */
  singleLine?: boolean;
  /** Pictures in the text. Without it one is shown as it is written. Whether
   *  it is given is read once, when the editor is made. */
  pictures?: RichTextPictures;
  /** Buttons of the app's own, last in the toolbar. */
  tools?: readonly RichTextTool[];
  /** Words kept as they were typed whatever marks they hold, as `>_<`. Read
   *  once, as above. */
  plain?: readonly string[];
  /** Read plain text that is pasted as Markdown. Read once, as above. */
  pasteMarkdown?: boolean;
  /** The most the Markdown may be. More can be written, and is said to be too
   *  much: the app is what doesn't take it. */
  maxLength?: number;
  /** A button that turns the text into its Markdown to write in, and back. The
   *  toolbar, keys, pictures and plug-ins work in both. Not for a single line. */
  markdownView?: boolean | RichTextMarkdownView;
  /** A key pressed in the text, ahead of the editor: `preventDefault` keeps it
   *  from it. */
  onKeyDown?: (event: KeyboardEvent) => void;
  ref?: Ref<RichTextHandle>;
  placeholder?: string;
  autoFocus?: boolean;
  /** For the text, as its height. */
  className?: string;
  /** The text's id. A `<label>` for it names it; in a `Field` it has the
   *  field's. */
  id?: string;
  /** The app's own nodes and behaviours. Read once, when the editor is made. */
  extension?: AnyLexicalExtension;
  /** How the app's own nodes are written: each `importRegExp` (or `regExp`)
   *  finds one in the Markdown, ahead of any mark, `replace` makes its node
   *  there and `export` writes it back, as it was. Read once, as above. */
  transformers?: readonly TextMatchTransformer[];
  /** Plug-ins, drawn after the text, with the editor at hand from
   *  `useLexicalComposerContext`. */
  children?: ReactNode;
}

const RichTextEditor = lazy(() => import("@/ui/rich-text/rich-text-editor"));

/**
 * Text with a little formatting, kept as Markdown: bold, italic, links,
 * headings and flat lists, fewer of them, or more. Nobody has to write
 * or read the marks; with `markdownView`, whoever wants to can.
 *
 * What a value holds beyond that (HTML, a format not offered) is shown as it
 * is written. It is kept to the letter until its own paragraph is changed, and
 * as plain words after; with `codeBlock` offered, it is a block of its Markdown
 * to edit, and stays what it is.
 */
export function RichText(props: RichTextProps) {
  return (
    <Suspense
      fallback={
        <Skeleton
          aria-hidden
          className={cn(props.readOnly ? "h-5" : props.singleLine ? "h-20" : "h-32")}
        />
      }
    >
      <RichTextEditor {...props} />
    </Suspense>
  );
}
