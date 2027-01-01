import type { TextMatchTransformer } from "@lexical/markdown";
import type { AnyLexicalExtension } from "lexical";
import { type AriaAttributes, lazy, type ReactNode, Suspense } from "react";

import { cn } from "@/ui/lib/utils";
import type { RichTextFormat } from "@/ui/rich-text/markdown";
import { Skeleton } from "@/ui/skeleton";

export type { RichTextFormat } from "@/ui/rich-text/markdown";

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
  /** What can be written, and is kept of what is pasted: all of them unless
   *  given. Read when the editor is made, as `singleLine` is; others make it
   *  again. */
  formats?: readonly RichTextFormat[];
  /** One line: Enter adds none, and pasted lines are joined. */
  singleLine?: boolean;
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
 * headings and flat lists, or fewer of them. Nobody writes or reads the marks.
 *
 * What a value holds beyond that (a table, a picture, a format not offered)
 * is shown as it is written. It is kept to the letter until its own paragraph
 * is changed, and as plain words after.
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
