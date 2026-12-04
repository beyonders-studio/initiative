/**
 * Sending somebody something: a line in their bell that opens it, on whichever
 * device they tap it, with a note if there is one.
 *
 * Above it are the other ways of handing it over: its link to copy, and an
 * export for whoever may. Below are the people of the thing's initiative, the
 * ones who changed the most there lately first, where the community ranks
 * engagement. Whoever can't open it yet is let in by a sender who may share
 * it, at the rung chosen here; otherwise the line tells them it is there, and
 * opening it offers to ask for access. The server decides who is which and
 * refuses anybody it may not tell.
 */

import { useLocation } from "@tanstack/react-router";
import { Check, Eye, MessageCircleQuestion, Pencil, Send, X } from "lucide-react";
import { type FormEvent, useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { ContentKind, SearchEntityType, Tool } from "@/api/generated/initiativeAPI.schemas";
import { ItemExportButton } from "@/components/exports/ItemExportButton";
import { MemberAvatar, type MemberLike } from "@/components/members/MemberSearchSelect";
import { useToolDetail } from "@/hooks/toolHooks";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useAuth } from "@/hooks/useAuth";
import { useServerUrl } from "@/hooks/useCopyLink";
import { useSendTo, useShareStanding } from "@/hooks/useShareRequests";
import { type MemberSearchScope, useMemberSearch } from "@/hooks/useUsers";
import { communityPath } from "@/lib/communityUrl";
import { entityRefTypeFor } from "@/lib/entityResolver";
import { toast } from "@/lib/mascotToast";
import { entityRefRoute, isBuiltInTool } from "@/lib/tools";
import { getUserDisplayName, getUserHandle } from "@/lib/userDisplay";
import type { DialogProps } from "@/types/dialog";
import { Button } from "@/ui/button";
import { Command, CommandEmpty, CommandInput, CommandItem, CommandList } from "@/ui/command";
import { CopyButton } from "@/ui/copy-button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/ui/dialog";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { cn } from "@/ui/lib/utils";
import { Textarea } from "@/ui/textarea";
import { ToggleGroup, ToggleGroupItem } from "@/ui/toggle-group";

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

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t("send.title")}</DialogTitle>
          <DialogDescription>{t("send.description")}</DialogDescription>
        </DialogHeader>
        <div className="space-y-2">
          <Label htmlFor={`${id}-link`}>{t("send.link")}</Label>
          <div className="flex gap-2">
            <Input
              id={`${id}-link`}
              value={url}
              readOnly
              className="min-w-0"
              onFocus={(event) => event.currentTarget.select()}
            />
            <CopyButton
              value={url}
              label={t("send.copyLink")}
              copiedMessage={t("common:pageLinkCopied")}
              size="default"
            />
          </div>
          {isBuiltInTool(kind) ? <ExportItem tool={kind} entityId={entityId} /> : null}
        </div>
        <form className="space-y-4 border-t pt-4" onSubmit={submit}>
          <div className="space-y-2">
            <Label htmlFor={`${id}-people`}>{t("send.people")}</Label>
            {chosen.length > 0 ? (
              <ul className="flex flex-wrap gap-2">
                {chosen.map((member) => (
                  <li
                    key={member.id}
                    className="flex items-center gap-1.5 rounded-full border py-0.5 pr-1 pl-0.5 text-sm"
                  >
                    <MemberAvatar user={member} />
                    {getUserDisplayName(member)}
                    <button
                      type="button"
                      className="rounded-full p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
                      aria-label={t("send.remove", { name: getUserDisplayName(member) })}
                      onClick={() => toggle(member)}
                    >
                      <X className="size-3.5" aria-hidden />
                    </button>
                  </li>
                ))}
              </ul>
            ) : null}
            {/* Searched on the server, so the list shows what it answers. */}
            <Command shouldFilter={false} className="rounded-md border bg-transparent">
              <CommandInput
                id={`${id}-people`}
                value={query}
                onValueChange={setQuery}
                placeholder={t("share.searchPeople")}
                disabled={sendTo.isPending}
              />
              <CommandList className="max-h-52 p-1">
                {search.isFetching && offered.length === 0 ? (
                  <p className="py-6 text-center text-muted-foreground text-sm">
                    {t("common:loading")}
                  </p>
                ) : (
                  <CommandEmpty>{t("share.noPeople")}</CommandEmpty>
                )}
                {offered.map((member) => (
                  <CommandItem
                    key={member.id}
                    value={String(member.id)}
                    onSelect={() => toggle(member)}
                    aria-checked={isChosen(member)}
                    disabled={sendTo.isPending}
                  >
                    <MemberAvatar user={member} />
                    <span className="min-w-0 flex-1 truncate">{getUserDisplayName(member)}</span>
                    {member.display_name?.trim() ? (
                      <span className="text-muted-foreground text-xs">{getUserHandle(member)}</span>
                    ) : null}
                    <Check className={cn(!isChosen(member) && "invisible")} aria-hidden />
                  </CommandItem>
                ))}
              </CommandList>
            </Command>
          </div>
          {mayLetIn ? (
            <div className="space-y-2">
              <Label id={`${id}-let-in`}>{t("send.letIn")}</Label>
              <ToggleGroup
                type="single"
                variant="outline"
                value={letIn}
                onValueChange={(next) => {
                  if (next) setLetIn(next as LetIn);
                }}
                aria-labelledby={`${id}-let-in`}
                className="flex-wrap justify-start"
                disabled={sendTo.isPending}
              >
                <ToggleGroupItem value="read" className="px-3">
                  <Eye />
                  {t("request.view")}
                </ToggleGroupItem>
                <ToggleGroupItem value="write" className="px-3">
                  <Pencil />
                  {t("request.edit")}
                </ToggleGroupItem>
                <ToggleGroupItem value="ask" className="px-3">
                  <MessageCircleQuestion />
                  {t("send.letAsk")}
                </ToggleGroupItem>
              </ToggleGroup>
            </div>
          ) : null}
          <Field label={t("request.note")}>
            <Textarea
              value={note}
              onChange={(event) => setNote(event.target.value)}
              placeholder={t("request.notePlaceholder")}
              maxLength={NOTE_MAX_LENGTH}
              rows={3}
              disabled={sendTo.isPending}
            />
          </Field>
          <div className="flex justify-end">
            <Button type="submit" pending={sendTo.isPending} disabled={chosen.length === 0}>
              <Send />
              {t("send.submit")}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
};

/** Exporting it, for whoever may, from the read its page has already made. A
 *  file's read carries the type and content its formats follow. */
const ExportItem = ({ tool, entityId }: { tool: Tool; entityId: number }) => {
  const { t } = useTranslation("access");
  const item = useToolDetail(tool, entityId).data;
  return item ? <ItemExportButton tool={tool} item={item} label={t("send.exportAs")} /> : null;
};
