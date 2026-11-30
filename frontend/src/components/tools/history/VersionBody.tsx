/**
 * An item's body as it was at a version, drawn on its page in place of the
 * live one while the version is chosen in its history: read-only, by the
 * body's own reading mode, and with "Show changes" against the version before
 * it marked on it.
 */

import { Fragment, type ReactNode, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import type { RevisionBodyContent } from "@/api/generated/initiativeAPI.schemas";
import { useVersionBody } from "@/hooks/useHistory";
import { Label } from "@/ui/label";
import { formatDateTime } from "@/ui/lib/formatDate";
import { cn } from "@/ui/lib/utils";
import { Skeleton } from "@/ui/skeleton";
import { StatusMessage } from "@/ui/status-message";
import { Switch } from "@/ui/switch";

import {
  type BodyAt,
  type BodyKind,
  type CellMarks,
  cellMarks,
  type DocumentBlock,
  documentChanges,
  MARK_COLORS,
  type Mark,
  markedScene,
} from "./bodies";

/** What an item with a body hands its history: how the body reads, and how a
 *  version of it is drawn, put back and copied. */
export interface BodyHistory {
  /** How two versions of it compare. */
  kind: BodyKind;
  /** The body as the item holds it now. */
  current: RevisionBodyContent | null;
  /** Draws a version of the body read-only, a spreadsheet's cells marked
   *  where `marks` says. */
  draw: (content: unknown, marks: CellMarks | null) => ReactNode;
  /** Puts a body back through the body's own save, over the one it holds now:
   *  rejects with why where it is refused. */
  save: (content: RevisionBodyContent) => Promise<unknown>;
  /** Makes a copy of the item holding `content` as its body, and opens it. */
  copy?: (content: RevisionBodyContent) => Promise<unknown>;
}

/** The version whose body the page draws, and the one Show changes compares
 *  it with: `previous` is null where there is none to compare. */
export interface ShownBody {
  id: number;
  at: string;
  name: string | null;
  body: BodyAt;
  previous: BodyAt | null;
}

/** The body a version shows, read where it is one of its saves. */
const useBodyAt = (kind: string, itemId: number, at: BodyAt | null, current: unknown) => {
  const read = useVersionBody(
    kind,
    itemId,
    at !== null && typeof at === "object" ? at.revision : null
  );
  if (at === "current") return { content: current, pending: false, failed: false, retry: null };
  return {
    content: read.data,
    pending: at === "load" || (at !== null && typeof at === "object" && read.isPending),
    failed: read.isError,
    retry: () => void read.refetch(),
  };
};

/** The classes inserted and removed words are marked with. */
const MARKED: Readonly<Record<Exclude<Mark, "changed">, string>> = {
  added: "rounded-sm bg-emerald-500/20 text-emerald-950 no-underline dark:text-emerald-50",
  removed: "rounded-sm bg-red-500/15 text-red-950 line-through dark:text-red-50",
};

const HEADINGS = new Set(["heading", "title"]);

/** A document's blocks with what changed in them marked. */
const DocumentChanges = ({ blocks }: { blocks: DocumentBlock[] }) => {
  const { t } = useTranslation("history");
  return (
    <div className="flex flex-col gap-2 rounded-xl border bg-card p-6 text-sm">
      {blocks.some((block) => block.mark) ? null : (
        <p className="text-muted-foreground">{t("body.unchanged")}</p>
      )}
      {blocks.map((block, index) => (
        <p
          // biome-ignore lint/suspicious/noArrayIndexKey: the blocks are the document's own order
          key={index}
          className={cn(
            "min-h-5 whitespace-pre-wrap break-words",
            HEADINGS.has(block.type) && "font-semibold text-base"
          )}
        >
          {block.pieces.map((piece, at) =>
            piece.mark === "added" ? (
              // biome-ignore lint/suspicious/noArrayIndexKey: the pieces are the block's own order
              <ins key={at} className={MARKED.added}>
                {piece.text}
              </ins>
            ) : piece.mark === "removed" ? (
              // biome-ignore lint/suspicious/noArrayIndexKey: the pieces are the block's own order
              <del key={at} className={MARKED.removed}>
                {piece.text}
              </del>
            ) : (
              // biome-ignore lint/suspicious/noArrayIndexKey: the pieces are the block's own order
              <Fragment key={at}>{piece.text}</Fragment>
            )
          )}
        </p>
      ))}
    </div>
  );
};

/** What each mark's colour says, for a body whose marks are colours. */
const Legend = () => {
  const { t } = useTranslation("history");
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-muted-foreground text-xs">
      {(Object.keys(MARK_COLORS) as Mark[]).map((mark) => (
        <li key={mark} className="flex items-center gap-1.5">
          <span
            aria-hidden
            className="inline-block size-3 rounded-sm"
            style={{ backgroundColor: MARK_COLORS[mark] }}
          />
          {t(`body.marks.${mark}`)}
        </li>
      ))}
    </ul>
  );
};

/** The body at the chosen version, with Show changes. */
export const VersionBodyView = ({
  shown,
  kind,
  itemId,
  body,
}: {
  shown: ShownBody;
  /** What the item's history is kept as. */
  kind: string;
  itemId: number;
  body: BodyHistory;
}) => {
  const { t } = useTranslation("history");
  const switchId = useId();
  const [asked, setAsked] = useState(false);
  // Nothing to compare with until the body before it is known and kept.
  const comparable =
    shown.previous !== null && (typeof shown.previous === "object" || shown.previous === "current");
  const changes = asked && comparable;
  const version = useBodyAt(kind, itemId, shown.body, body.current);
  const previous = useBodyAt(kind, itemId, changes ? shown.previous : null, body.current);

  let drawn: ReactNode;
  if (shown.body === "unkept") {
    drawn = (
      <p className="rounded-xl border bg-card p-6 text-muted-foreground text-sm">
        {t("body.unkept")}
      </p>
    );
  } else if (version.failed || previous.failed) {
    drawn = (
      <StatusMessage
        title={t("body.loadError")}
        onRetry={() => {
          version.retry?.();
          previous.retry?.();
        }}
      />
    );
  } else if (version.pending || (changes && previous.pending)) {
    drawn = <Skeleton className="h-96 w-full" />;
  } else if (!changes) {
    drawn = body.draw(version.content, null);
  } else if (body.kind === "document") {
    drawn = <DocumentChanges blocks={documentChanges(previous.content, version.content)} />;
  } else if (body.kind === "sheet") {
    drawn = body.draw(version.content, cellMarks(previous.content, version.content));
  } else {
    drawn = body.draw(markedScene(previous.content, version.content), null);
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border bg-muted/50 px-3 py-2">
        <p className="text-sm">
          {t("body.showing", { version: shown.name ?? formatDateTime(shown.at) })}
        </p>
        <div className="flex items-center gap-2">
          <Label htmlFor={switchId} className="text-sm">
            {t("body.showChanges")}
          </Label>
          <Switch
            id={switchId}
            checked={changes}
            disabled={!comparable}
            onCheckedChange={setAsked}
          />
        </div>
      </div>
      {changes && body.kind !== "document" ? <Legend /> : null}
      {/* Drawn afresh for what it shows: a body's editor reads its content
          once, when it mounts. */}
      <Fragment key={changes ? "changes" : "version"}>{drawn}</Fragment>
    </div>
  );
};
