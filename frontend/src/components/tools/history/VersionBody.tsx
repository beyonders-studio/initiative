/**
 * An item's body as it was at a version, drawn on its page in place of the
 * live one while the version is chosen in its history: read-only, by the
 * body's own reading mode, and with "Show changes" against an earlier point
 * marked on it, each change in the colour of whoever made it.
 */

import { Sparkles } from "lucide-react";
import { Fragment, type ReactNode, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { summarizeChanges } from "@/api/generated/history/history";
import type { RevisionBodyContent } from "@/api/generated/initiativeAPI.schemas";
import { type AISummary, SummarySheet } from "@/components/ai/SummarySheet";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useAIEnabled } from "@/hooks/useAIEnabled";
import { useVersionBodies, useVersionBody } from "@/hooks/useHistory";
import { Button } from "@/ui/button";
import { Label } from "@/ui/label";
import { formatDateTime } from "@/ui/lib/formatDate";
import { getUserHue } from "@/ui/lib/userColor";
import { cn } from "@/ui/lib/utils";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { Skeleton } from "@/ui/skeleton";
import { StatusMessage } from "@/ui/status-message";
import { Switch } from "@/ui/switch";

import {
  type BodyAt,
  type BodyKind,
  type CellTints,
  cellSteps,
  type DocumentBlock,
  documentChanges,
  documentSteps,
  elementSteps,
  markedScene,
} from "./bodies";
import { Who } from "./VersionChanges";
import type { Step } from "./versions";

/** What an item with a body hands its history: how the body reads, and how a
 *  version of it is drawn, put back and copied. */
export interface BodyHistory {
  /** How two versions of it compare. */
  kind: BodyKind;
  /** The body as the item holds it now. */
  current: RevisionBodyContent | null;
  /** Draws a version of the body read-only, a spreadsheet's cells tinted
   *  where `tints` says. */
  draw: (content: unknown, tints: CellTints | null) => ReactNode;
  /** Puts a body back through the body's own save, over the one it holds now:
   *  rejects with why where it is refused. */
  save: (content: RevisionBodyContent) => Promise<unknown>;
  /** Makes a copy of the item holding `content` as its body, and opens it. */
  copy?: (content: RevisionBodyContent) => Promise<unknown>;
}

/** A point Show changes may compare with: an earlier version, or when the
 *  reader last opened the item. */
export interface Against {
  /** What the sheet knows it by: a version's id, or {@link LAST_OPEN}. */
  key: string;
  at: string;
  name: string | null;
}

/** What Show changes compares with when the reader last opened the item. */
export const LAST_OPEN = "last-open";

/** The version whose body the page draws, and what Show changes compares it
 *  with: `previous` is null where there is nothing to compare with. */
export interface ShownBody {
  id: number;
  at: string;
  name: string | null;
  body: BodyAt;
  previous: BodyAt | null;
  /** The versions from `previous` to it, oldest first. */
  steps: Step[];
  /** The point compared with, and every point it may be, newest first. */
  against: string | null;
  choices: Against[];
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

type Makers = Step["who"];

/** How a change is drawn: tinted behind, and inked over or around. */
type Paint = { tint: string; ink: string };

/** The colours of whoever made a step: their own, where one person did,
 *  else a grey for everyone in it together. */
const paintOf = (who: Makers | undefined): Paint => {
  const person =
    who && who.editors.length === 1 && !who.installs.length && !who.swept ? who.editors[0] : null;
  if (person === null) return { tint: "hsl(0 0% 50% / 0.22)", ink: "hsl(0 0% 45%)" };
  const hue = getUserHue(person);
  return { tint: `hsl(${hue} 90% 50% / 0.22)`, ink: `hsl(${hue} 85% 40%)` };
};

const HEADINGS = new Set(["heading", "title"]);

/** A document's blocks with what changed in them marked in its maker's
 *  colours: words that came underlined, words that went struck through. */
const DocumentChanges = ({
  blocks,
  paint,
}: {
  blocks: DocumentBlock[];
  paint: (step: number | undefined) => Paint;
}) => {
  const { t } = useTranslation("history");
  return (
    <div className="flex flex-col gap-2 rounded-xl border bg-card p-6 text-sm">
      {blocks.some((block) => block.mark) ? null : (
        <p className="text-muted-foreground">{t("body.unchanged")}</p>
      )}
      {blocks.map((block, index) => {
        const { tint, ink } = paint(block.step);
        return (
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
                <ins
                  // biome-ignore lint/suspicious/noArrayIndexKey: the pieces are the block's own order
                  key={at}
                  className="rounded-sm underline decoration-2"
                  style={{ backgroundColor: tint, textDecorationColor: ink }}
                >
                  {piece.text}
                </ins>
              ) : piece.mark === "removed" ? (
                <del
                  // biome-ignore lint/suspicious/noArrayIndexKey: the pieces are the block's own order
                  key={at}
                  className="rounded-sm line-through decoration-2 opacity-70"
                  style={{ textDecorationColor: ink }}
                >
                  {piece.text}
                </del>
              ) : (
                // biome-ignore lint/suspicious/noArrayIndexKey: the pieces are the block's own order
                <Fragment key={at}>{piece.text}</Fragment>
              )
            )}
          </p>
        );
      })}
    </div>
  );
};

/** Who made the changes shown, each by the colour they are drawn in. */
const Legend = ({ steps }: { steps: Step[] }) => {
  const makers = new Map(steps.map((step) => [JSON.stringify(step.who), step.who]));
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-muted-foreground text-xs">
      {[...makers].map(([key, who]) => (
        <li key={key} className="flex items-center gap-1.5">
          <span
            aria-hidden
            className="inline-block size-3 rounded-sm"
            style={{ backgroundColor: paintOf(who).ink }}
          />
          <Who {...who} />
        </li>
      ))}
    </ul>
  );
};

/** The body at the chosen version, with Show changes against a point chosen
 *  beside it. */
export const VersionBodyView = ({
  shown,
  kind,
  itemId,
  initiativeId,
  body,
  changes: asked,
  onChanges,
  onAgainst,
}: {
  shown: ShownBody;
  /** What the item's history is kept as. */
  kind: string;
  itemId: number;
  /** The item's initiative, which AI may be kept out of. */
  initiativeId: number | null;
  body: BodyHistory;
  /** Whether Show changes is on. */
  changes: boolean;
  onChanges: (on: boolean) => void;
  /** Picks the point Show changes compares with. */
  onAgainst: (key: string) => void;
}) => {
  const { t } = useTranslation("history");
  const switchId = useId();
  const againstId = useId();
  const communityId = useActiveCommunityId();
  const { isEnabled: aiEnabled } = useAIEnabled(initiativeId);
  // Nothing to compare with until the body there is known and kept.
  const comparable =
    shown.previous !== null && (typeof shown.previous === "object" || shown.previous === "current");
  const changes = asked && comparable;
  // What a summary of the changes shown compares: two of the document's saves,
  // or one and the document as it is now. Kept for the comparison it was
  // written for, so closing the sheet does not lose it.
  const since = typeof shown.previous === "object" ? shown.previous?.revision : undefined;
  const until = typeof shown.body === "object" ? shown.body.revision : undefined;
  const compared = `${since}:${until}`;
  const [summarizing, setSummarizing] = useState(false);
  const [summary, setSummary] = useState<{ of: string; told: AISummary | null }>({
    of: compared,
    told: null,
  });
  // A version that changed no words (a rename) compares a save with itself.
  const summarizable =
    changes && aiEnabled && body.kind === "document" && since !== undefined && since !== until;
  const version = useBodyAt(kind, itemId, shown.body, body.current);
  const previous = useBodyAt(kind, itemId, changes ? shown.previous : null, body.current);
  // The body after each step but the last, which is the version's own.
  const between = useVersionBodies(
    kind,
    itemId,
    changes ? shown.steps.slice(0, -1).map((step) => step.revision) : []
  );
  const paint = (step: number | undefined) =>
    paintOf(step === undefined ? undefined : shown.steps[step - 1]?.who);

  let drawn: ReactNode;
  if (shown.body === "unkept") {
    drawn = (
      <p className="rounded-xl border bg-card p-6 text-muted-foreground text-sm">
        {t("body.unkept")}
      </p>
    );
  } else if (version.failed || previous.failed || between.failed) {
    drawn = (
      <StatusMessage
        title={t("body.loadError")}
        onRetry={() => {
          version.retry?.();
          previous.retry?.();
          between.retry();
        }}
      />
    );
  } else if (version.pending || (changes && (previous.pending || between.pending))) {
    drawn = <Skeleton className="h-96 w-full" />;
  } else if (!changes) {
    drawn = body.draw(version.content, null);
  } else {
    const bodies = [previous.content, ...between.contents, version.content];
    if (body.kind === "document") {
      drawn = (
        <DocumentChanges
          blocks={documentSteps(documentChanges(previous.content, version.content), bodies)}
          paint={paint}
        />
      );
    } else if (body.kind === "sheet") {
      const tints: CellTints = Object.fromEntries(
        Object.entries(cellSteps(bodies)).map(([sheet, cells]) => [
          sheet,
          Object.fromEntries(Object.entries(cells).map(([key, step]) => [key, paint(step).tint])),
        ])
      );
      drawn = body.draw(version.content, tints);
    } else {
      const steps = elementSteps(bodies);
      drawn = body.draw(
        markedScene(previous.content, version.content, (id) => paint(steps.get(id)).ink),
        null
      );
    }
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-2 rounded-md border bg-muted/50 px-3 py-2">
        <div className="flex flex-wrap items-center justify-between gap-3">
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
              onCheckedChange={onChanges}
            />
          </div>
        </div>
        {changes && shown.against !== null ? (
          <div className="flex flex-wrap items-center gap-2">
            <Label htmlFor={againstId} className="text-muted-foreground text-sm">
              {t("body.since")}
            </Label>
            <Select value={shown.against} onValueChange={onAgainst}>
              <SelectTrigger id={againstId} className="h-8 w-auto min-w-48">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {shown.choices.map((choice) => (
                  <SelectItem key={choice.key} value={choice.key}>
                    {choice.key === LAST_OPEN
                      ? t("body.lastOpen", { time: formatDateTime(choice.at) })
                      : (choice.name ?? formatDateTime(choice.at))}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            {summarizable ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="ml-auto"
                onClick={() => setSummarizing(true)}
              >
                <Sparkles className="h-4 w-4" aria-hidden />
                {t("body.summary.button")}
              </Button>
            ) : null}
          </div>
        ) : null}
      </div>
      {summarizable ? (
        <SummarySheet
          open={summarizing}
          onOpenChange={setSummarizing}
          request={(options, signal) =>
            summarizeChanges(communityId, kind, itemId, { since, until }, options, signal)
          }
          summary={summary.of === compared ? summary.told : null}
          onSummaryChange={(told) => setSummary({ of: compared, told })}
          words={{
            title: t("body.summary.title"),
            intro: t("body.summary.intro"),
            action: t("body.summary.action"),
            writing: t("body.summary.writing"),
            cut: (percent) => t("body.summary.cut", { percent }),
          }}
        />
      ) : null}
      {changes ? <Legend steps={shown.steps} /> : null}
      {/* Drawn afresh for what it shows: a body's editor reads its content
          once, when it mounts. */}
      <Fragment key={changes ? `changes:${shown.against}` : "version"}>{drawn}</Fragment>
    </div>
  );
};
