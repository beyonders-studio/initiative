import { X } from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { EndpointRef, FileRead } from "@/api/generated/initiativeAPI.schemas";
import { useReadPluginTool } from "@/api/generated/plugin-tools/plugin-tools";
import { DEFAULT_GRANTS } from "@/components/access/grants";
import { EntityPicker, type LinkableSuggestion } from "@/components/entities/EntityPicker";
import { SearchCategoryTabs } from "@/components/search/SearchCategoryTabs";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useUploadFile } from "@/hooks/useFiles";
import { type ToolRef, useRelate } from "@/hooks/useRelationships";
import { useSearchMembers } from "@/hooks/useUsers";
import { toast } from "@/lib/mascotToast";
import {
  canAssert,
  defaultGroupFor,
  type End,
  EndpointKind,
  edgeFor,
  linkChoices,
  type RelationGroup,
  usualFarEnd,
} from "@/lib/relationships";
import {
  DEFAULT_SEARCH_CATEGORY,
  isSearchCategory,
  type SearchCategory,
} from "@/lib/searchResults";
import { isBuiltInTool } from "@/lib/tools";
import { Button } from "@/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { Field } from "@/ui/field";
import { FileDropArea } from "@/ui/file-drop";
import { Input } from "@/ui/input";
import { fileIcon } from "@/ui/lib/fileIcon";
import { formatBytes, getFileTypeLabel, nameWithoutExtension } from "@/ui/lib/fileUtils";
import { cn } from "@/ui/lib/utils";
import { type Member, MemberPicker, type MemberScope } from "@/ui/member-picker";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { Tabs, TabsContent } from "@/ui/tabs";

/** What a link can end at, as the search tabs name them: a thing, or a member. */
const LINK_CATEGORIES: SearchCategory[] = ["tool", "member"];

/**
 * Anybody in the community. Who a link names need not be able to open the
 * thing it is on: "depends on our accountant" is still worth saying.
 */
const PEOPLE: MemberScope = { type: "community" };

interface AddLinkDialogProps {
  /** The thing being linked from. */
  entity: EndpointRef;
  /** Links made here stay inside one initiative, which the server enforces. */
  initiativeId: number | null;
  anchorTool?: ToolRef | null;
  /** The groups this surface lets somebody add to. */
  assertable: RelationGroup[];
  /** Whether a file may be uploaded here to link. */
  canUpload: boolean;
  /** A file dropped on the section before the dialog opened. */
  initialFile?: File | null;
  onClose: () => void;
}

/**
 * Make one link: find the thing or the person, or upload a file, then say how
 * the two relate.
 *
 * Mounted only while open, so every opening starts from nothing — or from the
 * file somebody dropped on the section to open it.
 *
 * An upload is the other way to name the far end. The upload becomes a file
 * in this initiative the moment the link is made, not before: choosing a file
 * and then closing the dialog leaves nothing behind.
 */
export const AddLinkDialog = ({
  entity,
  initiativeId,
  anchorTool,
  assertable,
  canUpload,
  initialFile = null,
  onClose,
}: AddLinkDialogProps) => {
  const { t } = useTranslation(["relations", "files"]);

  /** Set only once somebody overrides what was proposed for what they picked. */
  const [choiceKey, setChoiceKey] = useState<string | null>(null);
  /** The far thing's end in a sentence about ends, once somebody picks one. */
  const [pickedFarEnd, setPickedFarEnd] = useState<End | null>(null);
  const choose = (key: string | null) => {
    setChoiceKey(key);
    setPickedFarEnd(null);
  };
  const [category, setCategory] = useState<SearchCategory>(DEFAULT_SEARCH_CATEGORY);
  const [picked, setPicked] = useState<LinkableSuggestion | null>(null);
  const [person, setPerson] = useState<Member | null>(null);
  const [file, setFile] = useState<File | null>(canUpload ? initialFile : null);
  const [fileName, setFileName] = useState(() =>
    canUpload && initialFile ? nameWithoutExtension(initialFile.name) : ""
  );
  /**
   * The file an earlier attempt already made. If the upload landed and
   * the link did not, trying again links that file rather than uploading
   * the same file twice.
   */
  const [uploaded, setUploaded] = useState<{ file: File; created: FileRead } | null>(null);

  /** The far end's kind: who or what was picked, or the file an upload will become. */
  const farType = person
    ? EndpointKind.user
    : ((picked?.entity_type as EndpointKind | undefined) ?? (file ? EndpointKind.file : null));
  /**
   * A file somebody uploads is theirs, so every link to it is theirs to make.
   * A link to a person is the thing's to make, whichever way it runs, and this
   * dialog only opens for somebody who may change the thing.
   */
  const farWritable = person || file ? true : picked?.can_write !== false;
  const farTitle = person
    ? person.name
    : (picked?.title ?? (file ? fileName.trim() || file.name : null));

  /**
   * The links that can actually be made to what was picked.
   *
   * Reversing groups — "Blocking", "Made up of" — assert their edge from the
   * far end, which the server will only accept from somebody who may change it.
   * Offering them for a thing you can only read is offering a refusal. And
   * waiting on something is offered only where the thing can be waited on; see
   * `linkChoices`.
   */
  // What this dialog is opened on: a built-in kind's page.
  const anchor = entity.type as EndpointKind;
  const allowed = useMemo(
    () => assertable.filter((group) => canAssert(group, farWritable)),
    [assertable, farWritable]
  );
  const pluginTool = picked?.tool && !isBuiltInTool(picked.tool) ? picked.tool : null;
  const pluginItems = useReadPluginTool(useActiveCommunityId(), pluginTool ?? "", {
    query: { enabled: pluginTool !== null },
  }).data?.items;
  const offered = useMemo(
    () =>
      farType
        ? linkChoices(
            allowed,
            anchor,
            farType,
            pluginTool
              ? pluginItems?.some((item) => item.kind === farType && item.finishes)
              : undefined
          )
        : [],
    [allowed, farType, anchor, pluginTool, pluginItems]
  );

  /**
   * What the sentence currently says.
   *
   * An explicit choice wins. Otherwise the pair proposes one — never a
   * dependency; see `defaultGroupFor`. Nothing is proposed before something is
   * picked, because there is no pair to propose for and the question has not
   * been asked yet.
   */
  const proposed = farType ? defaultGroupFor(anchor, farType) : null;
  const chosen =
    offered.find((choice) => choice.key === choiceKey) ??
    offered.find((choice) => choice.key === proposed) ??
    offered[0];
  const farEnd = pickedFarEnd ?? (chosen && usualFarEnd(chosen));

  /**
   * Picking a different KIND of thing re-asks what the link says.
   *
   * The proposal is made for the pair, so a pair that changed should get its
   * own — but swapping one task for another after deliberately choosing
   * "blocked by" is correcting the thing, not the claim, and that choice is
   * kept.
   */
  const pick = (next: LinkableSuggestion | null) => {
    if (next?.entity_type !== farType) choose(null);
    setPicked(next);
    setFile(null);
  };

  const chooseFile = (next: File) => {
    if (farType !== EndpointKind.file) choose(null);
    setPicked(null);
    setFile(next);
    setFileName(nameWithoutExtension(next.name));
  };

  const clearFile = () => {
    setFile(null);
    setFileName("");
  };

  /** Another tab is another kind of far end, so what was picked on this one goes. */
  const switchTo = (next: string) => {
    if (!isSearchCategory(next)) return;
    setCategory(next);
    choose(null);
    setPicked(null);
    setPerson(null);
    clearFile();
  };

  const searchMembers = useSearchMembers();
  const upload = useUploadFile();
  const relate = useRelate(anchorTool, {
    onSuccess: () => {
      toast.success(file ? t("uploaded") : t("added"));
      onClose();
    },
  });

  const pending = upload.isPending || relate.isPending;
  const ready = Boolean(chosen && (person || picked || (file && fileName.trim() && initiativeId)));

  const submit = async () => {
    if (!chosen) return;
    let other: EndpointRef;
    if (person) {
      other = { type: EndpointKind.user, id: person.id };
    } else if (file) {
      if (initiativeId == null) return;
      let created = uploaded?.file === file ? uploaded.created : null;
      if (!created) {
        try {
          created = await upload.mutateAsync({
            file,
            name: fileName.trim() || file.name,
            initiative_id: initiativeId,
            grants: [...DEFAULT_GRANTS],
          });
        } catch {
          // The upload hook has already said what went wrong.
          return;
        }
        setUploaded({ file, created });
      }
      other = { type: EndpointKind.file, id: created.id };
    } else if (picked) {
      other = { type: picked.entity_type, id: picked.entity_id };
    } else {
      return;
    }
    relate.mutate(edgeFor(chosen, entity, other, farEnd));
  };

  // How the sentence in the dialog names this end: "This task is blocked by…".
  const anchorName = t(`anchor.${entity.type}` as "anchor.generic", {
    defaultValue: t("anchor.generic"),
  });

  const fileMark = file ? fileIcon({ mime_type: file.type, original_filename: file.name }) : null;

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{t("dialog.title")}</DialogTitle>
          <DialogDescription>
            {canUpload ? t("dialog.descriptionUpload") : t("dialog.description")}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          {/* The thing first. Nobody opens this thinking "part_of" — they
              think of the file they mean, and the picker offers what they
              looked at recently before they have typed anything. What the
              link SAYS is asked below, once there are two real names to say
              it about. A person is found where search finds people: on the
              Members tab, from the roster rather than the index. */}
          <Tabs value={category} onValueChange={switchTo}>
            <SearchCategoryTabs categories={LINK_CATEGORIES} />
            <TabsContent value="tool" className="space-y-4">
              {file && fileMark ? (
                <div className="flex items-center justify-between gap-3 rounded-lg border p-3">
                  <div className="flex min-w-0 items-center gap-3">
                    <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-muted">
                      <fileMark.Icon className={cn("h-5 w-5", fileMark.colorClass)} />
                    </div>
                    <div className="min-w-0">
                      <p className="truncate font-medium text-sm">{file.name}</p>
                      <p className="text-muted-foreground text-xs">
                        {getFileTypeLabel(file.type, file.name)} • {formatBytes(file.size)}
                      </p>
                    </div>
                  </div>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-8 w-8 shrink-0"
                    onClick={clearFile}
                    disabled={pending}
                    aria-label={t("dialog.upload.remove")}
                  >
                    <X className="h-4 w-4" />
                  </Button>
                </div>
              ) : (
                <EntityPicker
                  subject={entity}
                  initiativeId={initiativeId}
                  value={picked}
                  onChange={pick}
                />
              )}

              {file ? (
                <Field label={t("dialog.upload.name")}>
                  <Input
                    value={fileName}
                    onChange={(event) => setFileName(event.target.value)}
                    disabled={pending}
                  />
                </Field>
              ) : canUpload ? (
                /* The other way to name the far end: something that is not in
                   the app yet. */
                <FileDropArea onFile={chooseFile} prompt={t("dialog.upload.prompt")} />
              ) : null}
            </TabsContent>
            <TabsContent value="member">
              <MemberPicker
                searchMembers={searchMembers}
                scope={PEOPLE}
                value={person?.id ?? null}
                selected={person}
                onChange={(_id, member) => setPerson(member)}
                placeholder={t("dialog.entityPlaceholder")}
                emptyMessage={t("dialog.noPeople")}
                aria-label={t("dialog.person")}
              />
            </TabsContent>
          </Tabs>

          {farType && farTitle ? (
            <Field
              label={t("dialog.sentenceLabel")}
              hint={allowed.length < assertable.length && t("dialog.readOnlyTarget")}
            >
              {/* Read as one sentence, with both ends named: "This task is
                  part of Ship the API". Seeing the claim written out is what
                  tells somebody it is the wrong one — and the verb in the
                  middle of it is visibly the part they can change. One about
                  ends has a second: "This task starts after Ship the API
                  finishes". */}
              <div className="flex flex-wrap items-center gap-2 rounded-lg border bg-muted/40 p-3">
                <span className="font-medium text-sm">{anchorName}</span>
                <Select value={chosen?.key} onValueChange={choose}>
                  <SelectTrigger className="w-auto min-w-44 bg-background">
                    <SelectValue placeholder={t("dialog.relationship")} />
                  </SelectTrigger>
                  <SelectContent>
                    {offered.map(({ key, group, end }) => (
                      <SelectItem key={key} value={key}>
                        {end
                          ? t(`dialog.waits.${group.key as "blockedBy" | "blocks"}.${end}`)
                          : t(`groups.${group.key}.option`)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <span className="min-w-0 truncate font-medium text-sm">{farTitle}</span>
                {chosen?.end ? (
                  <Select value={farEnd} onValueChange={(value) => setPickedFarEnd(value as End)}>
                    <SelectTrigger
                      className="w-auto gap-2 bg-background"
                      aria-label={t("dialog.farEndLabel", { title: farTitle })}
                    >
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {(["finish", "start"] as const).map((end) => (
                        <SelectItem key={end} value={end}>
                          {t(`dialog.farEnd.${end}`)}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                ) : null}
              </div>
            </Field>
          ) : null}
        </div>
        <DialogFooter>
          <Button type="button" onClick={() => void submit()} pending={pending} disabled={!ready}>
            {pending
              ? upload.isPending
                ? t("dialog.uploading")
                : t("dialog.submitting")
              : file
                ? t("dialog.submitUpload")
                : t("dialog.submit")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
