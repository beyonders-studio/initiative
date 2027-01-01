import { type AriaAttributes, lazy, type Ref, Suspense } from "react";

import { cn } from "@/ui/lib/utils";
import type { RichTextHandle } from "@/ui/rich-text/rich-text";
import { Skeleton } from "@/ui/skeleton";

export interface MentionComposerProps
  extends Pick<AriaAttributes, "aria-label" | "aria-describedby" | "aria-invalid"> {
  /** The text, as Markdown. */
  value: string;
  /** What is written, at each change to what it says: opening saved text
   *  changes nothing. */
  onChange: (value: string) => void;
  /** Whose members `@` offers and whose tools `#` searches. */
  initiativeId: number;
  /** The thing being written about, as a reference (`task:12`). Never offered:
   *  text about something does not point back at it. */
  subject?: string | null;
  /** Stores a picture and answers with its address. */
  onUploadImage: (file: File) => Promise<string>;
  /** Whether a picture is still on its way: saved now, the text would lack it. */
  onUploading?: (uploading: boolean) => void;
  id?: string;
  placeholder?: string;
  maxLength?: number;
  disabled?: boolean;
  autoFocus?: boolean;
  /** A reply box or an inline edit: less high. */
  compact?: boolean;
  /** For the text, as its type scale. */
  className?: string;
  /** A key pressed in the text, unless the mention picker is open: it has the
   *  keyboard first. */
  onKeyDown?: (event: KeyboardEvent) => void;
  ref?: Ref<RichTextHandle>;
}

const MentionEditor = lazy(() => import("./MentionEditor"));

/**
 * Where comments and descriptions are written: text that looks as it will when
 * it is read, and can name people and things. `@` is for a member of the
 * initiative, `#` for anything in it and `[[` for a tool, made on the spot when
 * it does not exist yet.
 *
 * What it holds is Markdown with the mention syntax in it, so whatever stores
 * the text stores the mentions with it. The editor loads when one is drawn.
 */
export const MentionComposer = (props: MentionComposerProps) => (
  <Suspense
    fallback={<Skeleton aria-hidden className={cn("w-full", props.compact ? "h-28" : "h-36")} />}
  >
    <MentionEditor {...props} />
  </Suspense>
);
