import {
  FileCode,
  FileSpreadsheet,
  Files,
  FileText,
  ImageIcon,
  Link as LinkIcon,
  Plus,
  Presentation,
  Upload,
  X,
} from "lucide-react";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  CollectionRead,
  FileRead,
  FolderRead,
  ResourceGrantSchema,
} from "@/api/generated/initiativeAPI.schemas";
import { FileType, SearchEntityType } from "@/api/generated/initiativeAPI.schemas";
import { CreateAccessSection } from "@/components/access/CreateAccessSection";
import { DEFAULT_GRANTS } from "@/components/access/grants";
import { EntityLinkField } from "@/components/entities/EntityLinkField";
import {
  EMPTY_REQUIRED,
  missingIn,
  RequiredValues,
  valuesOf,
} from "@/components/layouts/RequiredValues";
import {
  asksForProperties,
  propertyKeys,
} from "@/components/tools/files/collections/RequiredPropertiesDialog";
import { CreateInFolderField } from "@/components/tools/folders/CreateInFolderField";
import { useCreateFile, useUploadFile } from "@/hooks/useFiles";
import { useInitiative } from "@/hooks/useInitiatives";
import { useRelateMany } from "@/hooks/useRelationships";
import { useCommunityPickerSuggestions } from "@/hooks/useSearch";
import { toast } from "@/lib/mascotToast";
import { EndpointKind, type LinkedRef } from "@/lib/relationships";
import type { UploadBatch } from "@/lib/uploadQueue";
import type { DialogProps } from "@/types/dialog";
import { Button } from "@/ui/button";
import { Combobox } from "@/ui/combobox";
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
import { Label } from "@/ui/label";
import { fileIcon } from "@/ui/lib/fileIcon";
import type { EditorFileType } from "@/ui/lib/fileTypes";
import { formatBytes, getFileTypeLabel, nameWithoutExtension } from "@/ui/lib/fileUtils";
import { listFormat, numberFormat } from "@/ui/lib/intl";
import { matchSmartLinkProvider, SUPPORTED_PROVIDER_BADGES } from "@/ui/lib/smartLinkProviders";
import type { DroppedFile } from "@/ui/lib/useFileDrop";
import { cn } from "@/ui/lib/utils";
import { Progress } from "@/ui/progress";
import { RadioGroup, RadioGroupItem } from "@/ui/radio-group";
import { Switch } from "@/ui/switch";
import { Tabs, TabsBar, TabsContent, TabsTrigger } from "@/ui/tabs";

type CreateFileDialogProps = DialogProps & {
  /** The initiative the file is made in. */
  initiativeId: number;
  /** The folder it is made in, which the dialog names; none without one. */
  folder?: Pick<FolderRead, "id" | "name"> | null;
  /** What it starts out linked to: the project whose page opened it. */
  links?: LinkedRef[];
  /** Called after successful creation/upload */
  onSuccess?: (file: FileRead) => void;
  /** Files dropped on the page to open this; the dialog opens on Upload holding them. */
  initialFiles?: DroppedFile[];
  /** The page's queue, which many files or a folder go up in, shown on the
   *  page. Without one, an upload is one file. */
  queue?: (batch: UploadBatch) => void;
  /** The collection the files go in, with what its file page requires of
   *  them: the dialog only uploads then, always through the queue. */
  collection?: {
    collection: Pick<CollectionRead, "id" | "name" | "initiative_id" | "file_properties">;
    required: readonly string[];
  };
};

/** Nothing dropped, and no links picked. */
const NONE: never[] = [];

/** The file types made from scratch here; files come in by upload, and
 *  smart links from their own tab. */
type NewFileType = Exclude<EditorFileType, typeof FileType.url>;

const NEW_FILE_TYPES = [
  { type: FileType.lexical, labelKey: "create.fileTypeText" },
  { type: FileType.sheet, labelKey: "create.fileTypeSpreadsheet" },
  { type: FileType.excalidraw, labelKey: "create.fileTypeWhiteboard" },
] as const satisfies readonly { type: NewFileType; labelKey: string }[];

/** The types a new file can be, as a row of tiles to pick one from. */
const NewFileTypePicker = ({
  value,
  onChange,
}: {
  value: NewFileType;
  onChange: (type: NewFileType) => void;
}) => {
  const { t } = useTranslation("files");
  const id = useId();
  return (
    <div className="space-y-2">
      <Label id={id}>{t("create.fileTypeLabel")}</Label>
      <RadioGroup
        aria-labelledby={id}
        value={value}
        onValueChange={(next) => onChange(next as NewFileType)}
        className="grid-cols-fill-24/3"
      >
        {NEW_FILE_TYPES.map(({ type, labelKey }) => {
          const { Icon, colorClass } = fileIcon({ file_type: type });
          return (
            <div
              key={type}
              className="relative flex flex-col items-center gap-2 rounded-md border px-2 py-3 text-center hover:bg-muted has-data-[state=checked]:border-primary has-data-[state=checked]:bg-primary/10 has-focus-visible:ring-2 has-focus-visible:ring-ring"
            >
              {/* The radio covers its tile, unseen, so all of the tile picks it. */}
              <RadioGroupItem
                value={type}
                aria-label={t(labelKey)}
                className="absolute inset-0 aspect-auto h-full w-full cursor-pointer rounded-md opacity-0"
              />
              <Icon className={cn("h-8 w-8", colorClass)} aria-hidden="true" />
              <span className="font-medium text-sm">{t(labelKey)}</span>
            </div>
          );
        })}
      </RadioGroup>
    </div>
  );
};

export const CreateFileDialog = ({
  open,
  onOpenChange,
  initiativeId,
  folder = null,
  links: startingLinks = NONE,
  onSuccess,
  initialFiles = NONE,
  queue,
  collection,
}: CreateFileDialogProps) => {
  const { t, i18n } = useTranslation(["files", "common", "relations"]);
  const locale = i18n.resolvedLanguage ?? i18n.language;
  const percent = numberFormat(locale, { style: "percent", maximumFractionDigits: 0 });

  const [createDialogTab, setCreateDialogTab] = useState<"new" | "upload" | "smartLink">(
    collection ? "upload" : "new"
  );
  const [newTitle, setNewTitle] = useState("");
  const [selectedTemplateId, setSelectedTemplateId] = useState("");
  // Server search only returns matches for the live query, so the picker can't
  // look the selected template's title up from the current page — remember it.
  const [selectedTemplateLabel, setSelectedTemplateLabel] = useState<string | null>(null);
  const [templateSearch, setTemplateSearch] = useState("");
  const [isTemplateFile, setIsTemplateFile] = useState(false);
  const [newFileType, setNewFileType] = useState<NewFileType>(FileType.lexical);
  const [picked, setPicked] = useState<DroppedFile[]>(NONE);
  const [smartLinkUrl, setSmartLinkUrl] = useState("");
  const [grants, setGrants] = useState<ResourceGrantSchema[]>([...DEFAULT_GRANTS]);
  const [links, setLinks] = useState<LinkedRef[]>(startingLinks);
  // Read when the dialog closes, so a caller's new array each render does not
  // reset it.
  const firstLinks = useRef(startingLinks);
  firstLinks.current = startingLinks;
  const inCollection = Boolean(collection);
  const [draft, setDraft] = useState(EMPTY_REQUIRED);
  // How much of the file being uploaded has arrived, and how to stop it.
  const [sent, setSent] = useState(0);
  const sending = useRef<AbortController | null>(null);

  const initiative = useInitiative(open ? initiativeId : null).data;

  // Template picker — the shared lookup, asked for blueprints, only while the
  // dialog is open. It opens on the templates most recently worked on, which is
  // the only way it can say that this community has any.
  const templates = useCommunityPickerSuggestions(templateSearch, {
    types: [SearchEntityType.file],
    is_template: true,
    enabled: open && !isTemplateFile,
  });

  const templateItems = useMemo(
    () =>
      templates.items.map((doc) => ({
        value: String(doc.entity_id),
        label: doc.title,
      })),
    [templates.items]
  );

  const clearTemplate = useCallback(() => {
    setSelectedTemplateId("");
    setSelectedTemplateLabel(null);
  }, []);

  // One loose file is named here as one made is; many, or any in a folder,
  // are each named after themselves.
  const [first] = picked;
  const selectedFile = picked.length === 1 && first.folders.length === 0 ? first.file : null;
  const many = picked.length > 0 && !selectedFile;
  const pick = (files: DroppedFile[]) => {
    setPicked(files);
    const [only] = files;
    if (files.length === 1 && only.folders.length === 0 && !newTitle.trim()) {
      setNewTitle(nameWithoutExtension(only.file.name));
    }
  };

  // Reset form when dialog closes
  useEffect(() => {
    if (open) {
      // Opened by a drop: the files are the whole of what was asked for.
      if (initialFiles.length > 0) {
        setCreateDialogTab("upload");
        setPicked(initialFiles);
        const [only] = initialFiles;
        if (initialFiles.length === 1 && only.folders.length === 0) {
          setNewTitle(nameWithoutExtension(only.file.name));
        }
      }
    } else {
      // Closing the dialog stops an upload still under way.
      sending.current?.abort();
      sending.current = null;
      setSent(0);
      setNewTitle("");
      clearTemplate();
      setIsTemplateFile(false);
      setNewFileType(FileType.lexical);
      setPicked(NONE);
      setSmartLinkUrl("");
      setCreateDialogTab(inCollection ? "upload" : "new");
      setGrants([...DEFAULT_GRANTS]);
      setLinks(firstLinks.current);
      setDraft(EMPTY_REQUIRED);
    }
  }, [open, initialFiles, clearTemplate, inCollection]);

  // Clear template when "save as template" is toggled on
  useEffect(() => {
    if (isTemplateFile && selectedTemplateId) {
      clearTemplate();
    }
  }, [isTemplateFile, selectedTemplateId, clearTemplate]);

  // Clear template when the file type changes so we don't accidentally
  // copy a text template into a whiteboard (or vice versa).
  useEffect(() => {
    clearTemplate();
  }, [newFileType, clearTemplate]);

  // What was picked is linked once the file is made, through the route that
  // links many, as the queue links its files.
  const relate = useRelateMany();
  const made = (file: FileRead, attached: string, alone: string) => {
    if (links.length > 0) relate.mutate({ type: EndpointKind.file, ids: [file.id], links });
    toast.success(links.length > 0 ? attached : alone);
    onOpenChange(false);
    onSuccess?.(file);
  };

  const createFile = useCreateFile({
    onSuccess: (file) => made(file, t("create.createdAttached"), t("create.created")),
  });

  const uploadFile = useUploadFile({
    onSuccess: (file) => made(file, t("create.uploadedAttached"), t("create.uploaded")),
  });

  // What the collection's file page requires of the files going in, asked
  // here once for all of them.
  const asked =
    collection && asksForProperties(collection.collection, collection.required)
      ? propertyKeys(collection.required)
      : [];
  const missing = collection ? missingIn(asked, draft, collection.collection.file_properties) : [];
  // A collection's files, many files and folders go up in the page's queue.
  const queued = Boolean(queue) && (Boolean(collection) || many);
  const folderNames = [...new Set(picked.flatMap(({ folders }) => folders.slice(0, 1)))];

  const isCreating = createFile.isPending || uploadFile.isPending;
  const canSubmitNew = newTitle.trim() && !isCreating;
  // Many files need the queue; one is named here.
  const canSubmitUpload = Boolean(
    (many ? queued : selectedFile && newTitle.trim()) && missing.length === 0 && !isCreating
  );
  const trimmedSmartLinkUrl = smartLinkUrl.trim();
  const smartLinkProviderMatch = useMemo(
    () => (trimmedSmartLinkUrl ? matchSmartLinkProvider(trimmedSmartLinkUrl) : null),
    [trimmedSmartLinkUrl]
  );
  const smartLinkUrlIsHttp = /^https?:\/\//.test(trimmedSmartLinkUrl);
  const canSubmitSmartLink = Boolean(newTitle.trim() && smartLinkUrlIsHttp && !isCreating);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>
            {collection
              ? t("collections.upload.title", { name: collection.collection.name })
              : t("create.title")}
          </DialogTitle>
          <DialogDescription>
            {startingLinks.length > 0
              ? t("create.descriptionAttach")
              : t("create.descriptionStandalone")}
          </DialogDescription>
        </DialogHeader>

        <Tabs
          value={createDialogTab}
          onValueChange={(value) => setCreateDialogTab(value as "new" | "upload" | "smartLink")}
        >
          {/* Into a collection, a file is only uploaded. */}
          {collection ? null : (
            <TabsBar>
              <TabsTrigger value="new" className="flex items-center gap-2">
                <Plus className="h-4 w-4" />
                {t("create.tabNew")}
              </TabsTrigger>
              <TabsTrigger value="upload" className="flex items-center gap-2">
                <Upload className="h-4 w-4" />
                {t("create.tabUpload")}
              </TabsTrigger>
              <TabsTrigger value="smartLink" className="flex items-center gap-2">
                <LinkIcon className="h-4 w-4" />
                {t("create.tabSmartLink")}
              </TabsTrigger>
            </TabsBar>
          )}

          {/* What a new file is, then the shared fields: Title and Initiative */}
          <div className="mt-4 space-y-4">
            {createDialogTab === "new" ? (
              <NewFileTypePicker value={newFileType} onChange={setNewFileType} />
            ) : null}
            {createDialogTab === "upload" && many ? null : (
              <Field label={t("create.titleLabel")}>
                <Input
                  value={newTitle}
                  onChange={(e) => setNewTitle(e.target.value)}
                  placeholder={
                    createDialogTab === "upload"
                      ? t("create.titlePlaceholderStandalone")
                      : t("create.titlePlaceholderAttach")
                  }
                />
              </Field>
            )}
            <div className="space-y-2">
              <Label>{t("create.initiativeLabel")}</Label>
              <div className="rounded-md border px-3 py-2 text-sm">
                {initiative?.name ?? t("common:loading")}
              </div>
            </div>
            {folder ? <CreateInFolderField folder={folder} /> : null}
          </div>

          {/* New file tab content */}
          <TabsContent value="new" className="mt-4 space-y-4">
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <Label>{t("create.templateLabel")}</Label>
                {selectedTemplateId && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-auto px-2 py-1 text-xs"
                    onClick={clearTemplate}
                  >
                    <X className="h-3 w-3" />
                    {t("create.clear")}
                  </Button>
                )}
              </div>
              <Combobox
                items={templateItems}
                value={selectedTemplateId || null}
                selectedLabel={selectedTemplateLabel}
                onValueChange={(value) => {
                  setSelectedTemplateId(value);
                  setSelectedTemplateLabel(
                    templateItems.find((item) => item.value === value)?.label ?? null
                  );
                }}
                onSearchChange={setTemplateSearch}
                loading={templates.isFetching}
                disabled={isTemplateFile}
                placeholder={t("create.selectTemplate")}
                searchPlaceholder={t("create.searchTemplates")}
                emptyMessage={t("create.noTemplates")}
                aria-label={t("create.templateLabel")}
              />
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-muted/40 p-3">
              <div>
                <p className="font-medium text-sm">{t("create.saveAsTemplate")}</p>
                <p className="text-muted-foreground text-xs">{t("create.templateDescription")}</p>
              </div>
              <Switch
                id="create-doc-is-template"
                checked={isTemplateFile}
                onCheckedChange={setIsTemplateFile}
                aria-label={t("create.templateToggle")}
              />
            </div>
          </TabsContent>

          {/* Upload file tab content */}
          <TabsContent value="upload" className="mt-4 space-y-4">
            <div className="space-y-2">
              <Label>{t("create.fileLabel")}</Label>
              {selectedFile ? (
                <div className="flex items-center justify-between rounded-lg border p-3">
                  <div className="flex items-center gap-3">
                    <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-muted">
                      {getFileTypeLabel(selectedFile.type, selectedFile.name) === "Image" ? (
                        <ImageIcon className="h-5 w-5 text-emerald-500" />
                      ) : getFileTypeLabel(selectedFile.type, selectedFile.name) === "Markdown" ? (
                        <FileCode className="h-5 w-5 text-indigo-500" />
                      ) : getFileTypeLabel(selectedFile.type, selectedFile.name) === "Excel" ? (
                        <FileSpreadsheet className="h-5 w-5 text-green-600" />
                      ) : getFileTypeLabel(selectedFile.type, selectedFile.name) ===
                        "PowerPoint" ? (
                        <Presentation className="h-5 w-5 text-orange-600" />
                      ) : (
                        <FileText className="h-5 w-5 text-blue-600" />
                      )}
                    </div>
                    <div>
                      <p className="max-w-[200px] truncate font-medium text-sm">
                        {selectedFile.name}
                      </p>
                      <p className="text-muted-foreground text-xs">
                        {getFileTypeLabel(selectedFile.type, selectedFile.name)} •{" "}
                        {formatBytes(selectedFile.size)}
                      </p>
                    </div>
                  </div>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    aria-label={t("create.clear")}
                    onClick={() => setPicked(NONE)}
                  >
                    <X className="h-4 w-4" />
                  </Button>
                </div>
              ) : many ? (
                <div className="flex items-center justify-between rounded-lg border p-3">
                  <div className="flex items-center gap-3">
                    <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-muted">
                      <Files className="h-5 w-5 text-blue-600" />
                    </div>
                    <div className="min-w-0">
                      <p className="font-medium text-sm">
                        {t("create.many.count", { count: picked.length })}
                      </p>
                      {folderNames.length > 0 ? (
                        <p className="text-muted-foreground text-xs">
                          {t("create.many.folders", {
                            count: folderNames.length,
                            names: listFormat(locale).format(folderNames),
                          })}
                        </p>
                      ) : null}
                    </div>
                  </div>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    aria-label={t("create.clear")}
                    onClick={() => setPicked(NONE)}
                  >
                    <X className="h-4 w-4" />
                  </Button>
                </div>
              ) : (
                <FileDropArea
                  onFile={(file) => pick([{ file, folders: [] }])}
                  onFiles={queue ? pick : undefined}
                  prompt={queue ? t("create.dropManyPrompt") : t("create.dropPrompt")}
                />
              )}
              <p className="whitespace-pre-line text-muted-foreground text-xs">
                {t("create.fileHelp")}
              </p>
            </div>
            {collection && asked.length > 0 ? (
              <RequiredValues
                keys={asked}
                definitions={collection.collection.file_properties}
                draft={draft}
                onChange={setDraft}
                initiativeId={collection.collection.initiative_id}
                idPrefix="upload-required"
              />
            ) : null}
          </TabsContent>

          {/* Smart link tab content */}
          <TabsContent value="smartLink" className="mt-4 space-y-4">
            <Field label={t("create.smartLinkUrlLabel")} hint={t("create.smartLinkDisclaimer")}>
              <Input
                type="url"
                value={smartLinkUrl}
                onChange={(e) => setSmartLinkUrl(e.target.value)}
                placeholder={t("create.smartLinkUrlPlaceholder")}
                autoComplete="off"
              />
              <div className="flex items-center gap-2">
                <span className="text-muted-foreground text-xs">
                  {t("create.smartLinkSupportedProviders")}
                </span>
                <div className="flex flex-wrap items-center gap-2 text-muted-foreground">
                  {SUPPORTED_PROVIDER_BADGES.map((p) => (
                    <span
                      key={p.id}
                      title={p.label}
                      aria-label={p.label}
                      className="inline-flex"
                      role="img"
                    >
                      <p.icon className="h-4 w-4" aria-hidden="true" />
                    </span>
                  ))}
                </div>
              </div>
              {smartLinkProviderMatch ? (
                <div className="flex items-start gap-2 text-muted-foreground text-xs">
                  <smartLinkProviderMatch.icon className="mt-0.5 h-4 w-4 shrink-0" />
                  {smartLinkProviderMatch.canEmbed ? (
                    <span>
                      {t("create.smartLinkProviderDetected", {
                        provider: smartLinkProviderMatch.label,
                      })}
                    </span>
                  ) : smartLinkProviderMatch.embedHintKey ? (
                    <span>
                      <span className="font-medium">
                        {t("create.smartLinkNeedsEmbedUrl", {
                          provider: smartLinkProviderMatch.label,
                        })}
                      </span>{" "}
                      {t(smartLinkProviderMatch.embedHintKey)}
                    </span>
                  ) : smartLinkProviderMatch.id !== "generic" ? (
                    <span>
                      {t("create.smartLinkProviderOpensInTab", {
                        provider: smartLinkProviderMatch.label,
                      })}
                    </span>
                  ) : (
                    <span>{t("create.smartLinkGenericNote")}</span>
                  )}
                </div>
              ) : null}
            </Field>
          </TabsContent>
        </Tabs>

        <CreateAccessSection
          initiativeId={initiativeId}
          grants={grants}
          onChange={setGrants}
          defaultOpen={false}
        >
          <EntityLinkField
            label={t("relations:groups.attached.title")}
            initiativeId={initiativeId}
            value={links}
            onChange={setLinks}
          />
        </CreateAccessSection>

        {uploadFile.isPending ? (
          <Progress value={sent * 100} aria-label={t("create.uploadingFile")} />
        ) : null}

        <DialogFooter>
          {createDialogTab === "new" ? (
            <Button
              type="button"
              onClick={() => {
                const trimmedTitle = newTitle.trim();
                if (!trimmedTitle) return;
                createFile.mutate({
                  name: trimmedTitle,
                  initiative_id: initiativeId,
                  is_template: isTemplateFile,
                  template_id: selectedTemplateId ? Number(selectedTemplateId) : undefined,
                  folder_id: folder?.id,
                  file_type: newFileType,
                  grants,
                });
              }}
              pending={createFile.isPending}
              disabled={!canSubmitNew}
            >
              {createFile.isPending ? t("create.creating") : t("create.createFile")}
            </Button>
          ) : createDialogTab === "upload" ? (
            <Button
              type="button"
              onClick={() => {
                const trimmedTitle = newTitle.trim();
                if (queue && queued) {
                  queue({
                    initiativeId,
                    files: picked,
                    folderId: folder?.id ?? null,
                    grants,
                    links,
                    collection: collection && {
                      id: collection.collection.id,
                      properties: valuesOf(draft),
                    },
                    name: selectedFile ? trimmedTitle : undefined,
                  });
                  onOpenChange(false);
                  return;
                }
                if (!selectedFile || !trimmedTitle) return;
                sending.current = new AbortController();
                setSent(0);
                uploadFile.mutate({
                  file: selectedFile,
                  name: trimmedTitle,
                  initiative_id: initiativeId,
                  folder_id: folder?.id,
                  grants,
                  signal: sending.current.signal,
                  onProgress: (arrived, total) => setSent(total ? arrived / total : 1),
                });
              }}
              pending={uploadFile.isPending}
              disabled={!canSubmitUpload}
            >
              {uploadFile.isPending
                ? t("create.uploadingProgress", { percent: percent.format(sent) })
                : many
                  ? t("create.uploadMany", { count: picked.length })
                  : t("create.uploadFile")}
            </Button>
          ) : (
            <Button
              type="button"
              onClick={() => {
                const trimmedTitle = newTitle.trim();
                if (!trimmedTitle || !smartLinkUrlIsHttp) return;
                createFile.mutate({
                  name: trimmedTitle,
                  initiative_id: initiativeId,
                  folder_id: folder?.id,
                  file_type: FileType.url,
                  content: { url: trimmedSmartLinkUrl },
                  grants,
                });
              }}
              pending={createFile.isPending}
              disabled={!canSubmitSmartLink}
            >
              {createFile.isPending ? t("create.creating") : t("create.createSmartLink")}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
