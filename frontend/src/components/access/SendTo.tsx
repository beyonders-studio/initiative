/**
 * Sending somebody something: a line in their bell that opens it, on whichever
 * device they tap it, with a note if there is one.
 *
 * Its link comes first, to copy instead, with the rung beside it that lets in
 * whoever it is sent to who can't open it yet, for a sender who may share it;
 * otherwise the line tells them it is there, and opening it offers to ask for
 * access. Then the people of the thing's initiative, the ones who changed the
 * most there lately first, where the community ranks engagement, and the
 * note. An export, for whoever may, sits quietly opposite Send. The server
 * decides who is which and refuses anybody it may not tell.
 */

import { useLocation } from "@tanstack/react-router";
import {
  Check,
  Eye,
  type LucideIcon,
  MessageCircleQuestion,
  Pencil,
  Search,
  Send,
} from "lucide-react";
import { type FormEvent, useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { ContentKind, SearchEntityType, Tool } from "@/api/generated/initiativeAPI.schemas";
import { ExportButton } from "@/components/exports/ExportButton";
import { itemExportFormats, useWidgetPictures } from "@/components/exports/ItemExportButton";
import { MemberAvatar, type MemberLike } from "@/components/members/MemberSearchSelect";
import { useToolDetail } from "@/hooks/toolHooks";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useAuth } from "@/hooks/useAuth";
import { useServerUrl } from "@/hooks/useCopyLink";
import { useSendTo, useShareStanding } from "@/hooks/useShareRequests";
import { type MemberSearchScope, useMemberSearch } from "@/hooks/useUsers";
import { communityPath } from "@/lib/communityUrl";
import { entityRefTypeFor } from "@/lib/entityResolver";
import { exportFilenameStem } from "@/lib/exportDownload";
import { toast } from "@/lib/mascotToast";
import { entityRefRoute, isBuiltInTool, toolExportEndpoint, toolKebabSingular } from "@/lib/tools";
import { getUserDisplayName, getUserHandle } from "@/lib/userDisplay";
import type { DialogProps } from "@/types/dialog";
import { Button } from "@/ui/button";
import {
  Carousel,
  CarouselContent,
  CarouselItem,
  CarouselNext,
  CarouselPrevious,
} from "@/ui/carousel";
import { CopyButton } from "@/ui/copy-button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/ui/dialog";
import { Input } from "@/ui/input";
import { cn } from "@/ui/lib/utils";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { Textarea } from "@/ui/textarea";

/** Mirrors the backend's limit on a send's note, which is the authority. */
const NOTE_MAX_LENGTH = 1000;

/** What somebody who can't open it yet gets: let in to view or edit, or told
 *  it is there to ask for. */
type LetIn = "read" | "write" | "ask";

interface SendTarget {
  kind: ContentKind;
  entityId: number;
}

/** "Send to…" on anything with a page of its own, beside its subscribe bell. */
export const SendButton = ({ kind, entityId, className }: SendTarget & { className?: string }) => {
  const { t } = useTranslation("access");
  const [open, setOpen] = useState(false);
  const label = t("send.button");

  return (
    <>
      <button
        type="button"
        className={cn(
          "inline-flex size-9 shrink-0 items-center justify-center rounded-md text-muted-foreground transition hover:bg-accent hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
          className
        )}
        aria-label={label}
        title={label}
        onClick={() => setOpen(true)}
      >
        <Send className="size-4" aria-hidden />
      </button>
      {open ? (
        <SendToDialog open={open} onOpenChange={setOpen} kind={kind} entityId={entityId} />
      ) : null}
    </>
  );
};

/**
 * The address a sent thing opens at, as its bell line opens it: the `/go`
 * resolver, which finds where it lives today wherever it has moved since. A
 * kind with no address of its own is sent from its own page, so
 * that page is the link.
 */
const useSentLink = ({ kind, entityId }: SendTarget): string => {
  const communityId = useActiveCommunityId();
  const href = useLocation({ select: (location) => location.href });
  const refType = entityRefTypeFor(kind as SearchEntityType);
  return refType ? communityPath(communityId, entityRefRoute(refType, entityId)) : href;
};

const COMMUNITY_SCOPE: MemberSearchScope = { type: "community" };

export const SendToDialog = ({ open, onOpenChange, kind, entityId }: DialogProps & SendTarget) => {
  const { t } = useTranslation(["access", "common"]);
  const id = useId();
  const { user } = useAuth();
  // The tool that decides it, where the sender stands on it, and its
  // initiative: whose people are offered.
  const standing = useShareStanding(kind as SearchEntityType, entityId);
  const initiativeId = standing.data?.initiative_id;
  const mayLetIn = standing.data?.level === "owner";
  const url = useServerUrl()(useSentLink({ kind, entityId }));

  const [chosen, setChosen] = useState<MemberLike[]>([]);
  const [query, setQuery] = useState("");
  const [note, setNote] = useState("");
  const [letIn, setLetIn] = useState<LetIn>("read");

  const scope = useMemo<MemberSearchScope>(
    () => (initiativeId != null ? { type: "initiative", initiativeId } : COMMUNITY_SCOPE),
    [initiativeId]
  );
  const search = useMemberSearch(scope, { search: query, activeFirst: true });
  const offered = (search.data?.items ?? []).filter((member) => member.id !== user?.id);
  const isChosen = (member: MemberLike) => chosen.some((c) => c.id === member.id);
  const toggle = (member: MemberLike) =>
    setChosen((all) =>
      isChosen(member) ? all.filter((c) => c.id !== member.id) : [...all, member]
    );

  const sendTo = useSendTo({
    onSuccess: (result) => {
      toast.success(
        result.may_ask.length > 0
          ? t("send.sentSomeMayAsk", { count: result.may_ask.length })
          : t("send.sent")
      );
      onOpenChange(false);
    },
  });

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    sendTo.mutate({
      kind,
      entity_id: entityId,
      user_ids: chosen.map((member) => member.id),
      note: note.trim() || null,
      level: mayLetIn && letIn !== "ask" ? letIn : null,
    });
  };

  // Whoever is picked stays in view whatever the search shows.
  const people = [...chosen, ...offered.filter((member) => !isChosen(member))];

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" aria-describedby={undefined}>
        <DialogHeader>
          <DialogTitle>{t("send.title")}</DialogTitle>
        </DialogHeader>
        <form className="space-y-4" onSubmit={submit}>
          <div className="flex gap-2">
            <div className="relative min-w-0 flex-1">
              <Input
                aria-label={t("send.link")}
                value={url}
                readOnly
                className="pr-10"
                onFocus={(event) => event.currentTarget.select()}
              />
              <CopyButton
                value={url}
                aria-label={t("send.copyLink")}
                title={t("send.copyLink")}
                copiedMessage={t("common:pageLinkCopied")}
                variant="ghost"
                size="icon-sm"
                className="absolute top-1/2 right-0.5 -translate-y-1/2"
              />
            </div>
            {mayLetIn ? (
              <Select
                value={letIn}
                onValueChange={(next) => setLetIn(next as LetIn)}
                disabled={sendTo.isPending}
              >
                <SelectTrigger
                  aria-label={t("send.letIn")}
                  title={t("send.letIn")}
                  className="w-auto shrink-0 gap-2"
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent align="end">
                  <SelectItem value="read">
                    <LetInOption icon={Eye} label={t("request.view")} />
                  </SelectItem>
                  <SelectItem value="write">
                    <LetInOption icon={Pencil} label={t("request.edit")} />
                  </SelectItem>
                  <SelectItem value="ask">
                    <LetInOption icon={MessageCircleQuestion} label={t("send.letAsk")} />
                  </SelectItem>
                </SelectContent>
              </Select>
            ) : null}
          </div>
          <section className="space-y-2" aria-labelledby={`${id}-people`}>
            <div className="flex items-center justify-between gap-2">
              <h3 id={`${id}-people`} className="font-medium text-sm">
                {t("send.people")}
              </h3>
              {/* Searched on the server, so the shelf shows what it answers. */}
              <div className="relative w-44">
                <Search
                  className="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground"
                  aria-hidden
                />
                <Input
                  type="search"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  aria-label={t("share.searchPeople")}
                  placeholder={t("share.searchPeople")}
                  className="h-8 pl-8"
                  disabled={sendTo.isPending}
                />
              </div>
            </div>
            {people.length === 0 ? (
              <p className="py-6 text-center text-muted-foreground text-sm">
                {search.isFetching ? t("common:loading") : t("share.noPeople")}
              </p>
            ) : (
              <Carousel aria-labelledby={`${id}-people`}>
                <CarouselContent className="-ml-1">
                  {people.map((member) => {
                    const name = getUserDisplayName(member);
                    const picked = isChosen(member);
                    return (
                      <CarouselItem key={member.id} className="basis-auto pl-1">
                        <button
                          type="button"
                          className="flex w-16 flex-col items-center gap-1 rounded-md p-1 text-xs transition hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
                          aria-label={name}
                          aria-pressed={picked}
                          title={member.display_name?.trim() ? getUserHandle(member) : undefined}
                          onClick={() => toggle(member)}
                          disabled={sendTo.isPending}
                        >
                          <span className="relative">
                            <MemberAvatar
                              user={member}
                              className={cn(
                                "h-11 w-11 text-sm",
                                picked && "ring-2 ring-primary ring-offset-2 ring-offset-background"
                              )}
                            />
                            {picked ? (
                              <Check
                                className="absolute -right-1 -bottom-1 size-4 rounded-full bg-primary p-0.5 text-primary-foreground"
                                aria-hidden
                              />
                            ) : null}
                          </span>
                          <span className="w-full truncate text-center">{name}</span>
                        </button>
                      </CarouselItem>
                    );
                  })}
                </CarouselContent>
                <CarouselPrevious />
                <CarouselNext />
              </Carousel>
            )}
          </section>
          <Textarea
            value={note}
            onChange={(event) => setNote(event.target.value)}
            aria-label={t("request.note")}
            placeholder={t("request.notePlaceholder")}
            maxLength={NOTE_MAX_LENGTH}
            rows={3}
            disabled={sendTo.isPending}
          />
          <div className="flex items-center gap-2">
            {isBuiltInTool(kind) ? (
              <ExportItem tool={kind} entityId={entityId} onExport={() => onOpenChange(false)} />
            ) : null}
            <Button
              type="submit"
              className="ml-auto"
              pending={sendTo.isPending}
              disabled={chosen.length === 0}
            >
              <Send />
              {t("send.submit")}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
};

/** A rung as the menu and its button show it. */
const LetInOption = ({ icon: Icon, label }: { icon: LucideIcon; label: string }) => (
  <span className="flex items-center gap-2">
    <Icon className="size-4" aria-hidden />
    {label}
  </span>
);

/** Exporting it, for whoever may, in one of its formats, from the read its
 *  page has already made. A file's read carries the type its formats follow. */
const ExportItem = ({
  tool,
  entityId,
  onExport,
}: {
  tool: Tool;
  entityId: number;
  onExport: () => void;
}) => {
  const { t } = useTranslation("access");
  const item = useToolDetail(tool, entityId).data;
  const pictures = useWidgetPictures(tool, item);
  const formats = item ? itemExportFormats(tool, item) : [];
  if (!item?.can.export || formats.length === 0) return null;
  return (
    <ExportButton
      endpoint={toolExportEndpoint(tool)}
      params={{ ids: [entityId] }}
      formats={formats}
      filenameStem={exportFilenameStem(item.name, toolKebabSingular(tool))}
      label={t("send.exportAs")}
      variant="ghost"
      onExport={onExport}
      pictures={pictures}
    />
  );
};
