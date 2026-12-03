import { ArrowDown, ArrowUp, ArrowUpToLine, Pencil, Plus, Trash2 } from "lucide-react";
import { type ReactNode, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  MetadataType,
  type PropertyDefinitionCreate,
  type PropertyDefinitionGroup,
  type PropertyDefinitionRead,
  type PropertyDefinitionUpdate,
} from "@/api/generated/initiativeAPI.schemas";
import { SettingsSection } from "@/components/settings/SettingsSection";
import {
  useCreateProperty,
  useDeletePreview,
  useDeleteProperties,
  useDeleteProperty,
  usePromoteProperties,
  useProperties,
  usePropertyGroups,
  useUpdateProperty,
} from "@/hooks/useProperties";
import { toast } from "@/lib/mascotToast";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { Checkbox } from "@/ui/checkbox";
import { ColorPickerPopover } from "@/ui/color-picker-popover";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { colorCss } from "@/ui/lib/colors";
import { collator } from "@/ui/lib/intl";
import { ListSkeleton, SkeletonRegion } from "@/ui/page-skeletons";
import {
  DefinitionFields,
  type DefinitionSettings,
  definitionProblem,
} from "@/ui/properties/NewPropertyForm";
import {
  type MetadataOwner,
  normalizeOptionList,
  ownerColumns,
  typeRequiresOptions,
} from "@/ui/properties/propertyHelpers";
import { iconForPropertyType } from "@/ui/properties/propertyTypeIcons";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/ui/table";

/** A definition as the dialog edits it: its name and colour, and what it is
 *  defined as. */
type FormState = DefinitionSettings & { name: string; color: string | null };

const EMPTY_FORM: FormState = {
  name: "",
  color: null,
  type: MetadataType.text,
  options: null,
  currency: null,
  counter: null,
};

const definitionToFormState = (definition: PropertyDefinitionRead): FormState => ({
  name: definition.name,
  color: definition.color,
  type: definition.type,
  options: definition.options ?? null,
  currency: definition.currency ?? null,
  counter: definition.counter ?? null,
});

/** What a definition is called by its owner: the initiative's metadata, or a
 *  project's or a collection's property. */
const WORDS = {
  initiative: {
    description: "properties:manager.description",
    create: "properties:manager.newDefinition",
    edit: "properties:manager.editDefinition",
    delete: "properties:manager.delete",
    deleteTitle: "properties:manager.deleteConfirmTitle",
    deleteBody: "properties:manager.deleteConfirmBody",
    none: "properties:noMetadata",
  },
  project: {
    description: "projects:properties.description",
    create: "projects:properties.create",
    edit: "projects:properties.edit",
    delete: "projects:properties.delete",
    deleteTitle: "projects:properties.deleteTitle",
    deleteBody: "projects:properties.deleteBody",
    none: "projects:properties.none",
  },
  collection: {
    description: "files:collections.properties.description",
    create: "files:collections.properties.create",
    edit: "files:collections.properties.edit",
    delete: "files:collections.properties.delete",
    deleteTitle: "files:collections.properties.deleteTitle",
    deleteBody: "files:collections.properties.deleteBody",
    none: "files:collections.properties.none",
  },
} as const;

/** The words for `definition`, by whose it is; none is new metadata. */
const propertyWords = (definition?: PropertyDefinitionRead | null) =>
  WORDS[
    definition?.project_id != null
      ? "project"
      : definition?.collection_id != null
        ? "collection"
        : "initiative"
  ];

const PROPERTY_NAMESPACES = ["properties", "common", "files", "projects"] as const;

/**
 * A definition's name, options and their colors, color and currency, saved
 * as one change; or, given no `definition`, a new one, the `owner`'s property
 * or the initiative's metadata, whose type is chosen then and kept. Where one
 * is edited: the initiative's settings, and the layout editor's properties.
 */
const PropertyDialog = ({
  open,
  definition,
  initiativeId,
  owner,
  position = 0,
  onClose,
}: {
  open: boolean;
  /** The one to edit; left out, a new one. */
  definition?: PropertyDefinitionRead;
  initiativeId: number;
  /** Whose a new one is; left out, the initiative's metadata. */
  owner?: MetadataOwner;
  /** Where a new one goes among its owner's. */
  position?: number;
  onClose: () => void;
}) => {
  const { t } = useTranslation(PROPERTY_NAMESPACES);
  const words = definition ? propertyWords(definition) : WORDS[owner?.kind ?? "initiative"];
  const createMutation = useCreateProperty();
  const updateMutation = useUpdateProperty();
  const [formState, setFormState] = useState<FormState>(EMPTY_FORM);

  // Sync the form when the dialog opens, so one closed and another opened
  // without remounting starts from what the new one holds.
  useEffect(() => {
    if (!open) return;
    setFormState(definition ? definitionToFormState(definition) : EMPTY_FORM);
  }, [open, definition]);

  const title = definition ? words.edit : words.create;
  const submitting = createMutation.isPending || updateMutation.isPending;
  const canSubmit = formState.name.trim() !== "" && definitionProblem(formState) === null;

  const handleSubmit = async () => {
    if (!canSubmit) return;

    const trimmedName = formState.name.trim();
    const options = typeRequiresOptions(formState.type)
      ? normalizeOptionList(formState.options ?? [])
      : undefined;

    if (!definition) {
      const payload: PropertyDefinitionCreate = {
        name: trimmedName,
        type: formState.type,
        initiative_id: initiativeId,
        ...ownerColumns(owner),
        color: formState.color || null,
        options,
        ...(formState.type === MetadataType.currency ? { currency: formState.currency } : {}),
        ...(formState.type === MetadataType.counter ? { counter: formState.counter } : {}),
        position,
      };
      try {
        await createMutation.mutateAsync(payload);
        toast.success(t(title));
        onClose();
      } catch {
        // Error toast handled by the mutation hook.
      }
      return;
    }

    const payload: PropertyDefinitionUpdate = {
      name: trimmedName,
      color: formState.color || null,
      // Type is immutable on edit, so use the existing definition's type to
      // decide whether to include options in the PATCH payload.
      options: typeRequiresOptions(definition.type) ? options : undefined,
      currency: definition.type === MetadataType.currency ? formState.currency : undefined,
      counter: definition.type === MetadataType.counter ? formState.counter : undefined,
    };
    try {
      const response = await updateMutation.mutateAsync({
        propertyId: definition.id,
        data: payload,
      });
      if (response.orphaned_value_count > 0) {
        toast.warning(
          t("properties:manager.orphanedWarning", {
            count: response.orphaned_value_count,
          })
        );
      } else {
        toast.success(t(title));
      }
      onClose();
    } catch {
      // Error toast handled by the mutation hook.
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{t(title)}</DialogTitle>
          <DialogDescription>{t(words.description)}</DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          <DefinitionFields
            name={
              <Field label={t("properties:manager.nameLabel")}>
                <Input
                  value={formState.name}
                  onChange={(e) => setFormState((prev) => ({ ...prev, name: e.target.value }))}
                  autoFocus
                />
              </Field>
            }
            value={formState}
            onChange={setFormState}
            // Its type is chosen when it is made, and kept.
            types={definition ? [definition.type] : undefined}
            optionColors
          />

          <Field label={t("properties:manager.colorLabel")}>
            <ColorPickerPopover
              value={formState.color ?? ""}
              onChangeComplete={(value) => setFormState((prev) => ({ ...prev, color: value }))}
            />
          </Field>
        </div>

        <DialogFooter
          submitLabel={t("common:save")}
          pendingLabel={t("common:submitting")}
          onSubmit={() => void handleSubmit()}
          pending={submitting}
          disabled={!canSubmit}
        />
      </DialogContent>
    </Dialog>
  );
};

type DeletePreview = ReturnType<typeof useDeletePreview>;

/** Whether a delete may be confirmed: once the count for exactly what is being
 *  deleted has come back. Not while it loads or reloads (a count kept from an
 *  earlier ask may be for other fields), and not after it failed, so nobody
 *  deletes without being told which saved views it changes. */
const previewSettled = (preview: DeletePreview) => preview.isSuccess && !preview.isFetching;

/** What a delete's confirmation says: what goes with the fields, and how many
 *  saved views lose their filters on them, once that is known, or that it
 *  could not be found out, with a way to ask again. */
const DeleteBody = ({
  body,
  preview,
  fields = 1,
}: {
  body: string;
  preview: DeletePreview;
  /** How many fields are deleted. */
  fields?: number;
}) => {
  const { t } = useTranslation(PROPERTY_NAMESPACES);
  const sentence =
    fields === 1
      ? "properties:manager.deleteSavedViews"
      : "properties:manager.bulkDeleteSavedViews";
  const savedViews = previewSettled(preview) ? preview.data?.saved_views : undefined;
  const failed = preview.isError && !preview.isFetching;
  return (
    <>
      {body}
      {savedViews ? <> {t(sentence, { count: savedViews })}</> : null}
      {failed ? (
        <>
          {" "}
          {t("properties:manager.deletePreviewError")}{" "}
          <Button
            type="button"
            variant="link"
            size="sm"
            className="h-auto p-0"
            onClick={() => void preview.refetch()}
          >
            {t("common:tryAgain")}
          </Button>
        </>
      ) : null}
    </>
  );
};

/** Deleting `definition`, with every value of it, once asked; closed while
 *  none is given. */
const PropertyDeleteDialog = ({
  definition,
  onClose,
}: {
  definition: PropertyDefinitionRead | null;
  onClose: () => void;
}) => {
  const { t } = useTranslation(PROPERTY_NAMESPACES);
  const words = propertyWords(definition);
  const deleteMutation = useDeleteProperty();
  const preview = useDeletePreview(definition?.initiative_id, definition ? [definition.id] : []);
  const handleConfirm = async () => {
    if (!definition) return;
    try {
      await deleteMutation.mutateAsync(definition.id);
      toast.success(t(words.delete));
      onClose();
    } catch {
      // Error toast handled by the mutation hook.
    }
  };
  return (
    <ConfirmDialog
      open={definition !== null}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
      title={t(words.deleteTitle)}
      description={<DeleteBody body={t(words.deleteBody)} preview={preview} />}
      confirmLabel={t(words.delete)}
      onConfirm={() => void handleConfirm()}
      isLoading={deleteMutation.isPending}
      // Said before it is confirmed: held until the count has come back.
      confirmDisabled={!previewSettled(preview)}
      destructive
    />
  );
};

/**
 * Merging the properties selected into one of the initiative's metadata,
 * under a name: the metadata of that name and type if there is one, otherwise
 * a new one.
 */
const PromoteDialog = ({
  open,
  initiativeId,
  sources,
  metadata,
  onClose,
  onPromoted,
}: {
  open: boolean;
  initiativeId: number;
  sources: PropertyDefinitionRead[];
  /** The initiative's metadata, one of which a name may already be. */
  metadata: PropertyDefinitionRead[];
  onClose: () => void;
  onPromoted: () => void;
}) => {
  const { t } = useTranslation(PROPERTY_NAMESPACES);
  const promote = usePromoteProperties();
  const [name, setName] = useState("");
  const first = sources[0];
  const [prev, setPrev] = useState({ open, first });
  if (prev.open !== open || prev.first !== first) {
    setPrev({ open, first });
    if (open) setName(first?.name ?? "");
  }
  const trimmed = name.trim();
  const same = metadata.find(
    (definition) => definition.name.toLocaleLowerCase() === trimmed.toLocaleLowerCase()
  );
  const fits =
    same === undefined || (same.type === first?.type && same.currency === first?.currency);

  const handleSubmit = async () => {
    try {
      await promote.mutateAsync({
        initiative_id: initiativeId,
        ids: sources.map((source) => source.id),
        name: trimmed,
      });
      toast.success(t("properties:manager.promoted", { name: trimmed }));
      onPromoted();
    } catch {
      // Error toast handled by the mutation hook.
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{t("properties:manager.promote")}</DialogTitle>
          <DialogDescription>
            {t("properties:manager.promoteBody", { count: sources.length })}
          </DialogDescription>
        </DialogHeader>
        <Field
          label={t("properties:manager.nameLabel")}
          hint={
            same !== undefined && fits && t("properties:manager.promoteInto", { name: same.name })
          }
          error={same !== undefined && !fits && t("properties:manager.promoteTaken")}
        >
          <Input
            value={name}
            maxLength={100}
            onChange={(event) => setName(event.target.value)}
            autoFocus
          />
        </Field>
        <DialogFooter
          submitLabel={t("properties:manager.promote")}
          pendingLabel={t("common:submitting")}
          onSubmit={() => void handleSubmit()}
          pending={promote.isPending}
          disabled={!trimmed || !fits}
        />
      </DialogContent>
    </Dialog>
  );
};

/** Moving one of a list a place up or down, numbering each in the order
 *  shown. */
const useMoveDefinition = () => {
  const updateMutation = useUpdateProperty();
  const [moving, setMoving] = useState(false);
  const move = async (definitions: PropertyDefinitionRead[], index: number, by: -1 | 1) => {
    const order = [...definitions];
    const [moved] = order.splice(index, 1);
    order.splice(index + by, 0, moved);
    setMoving(true);
    try {
      await Promise.all(
        order.flatMap((definition, position) =>
          definition.position === position
            ? []
            : [updateMutation.mutateAsync({ propertyId: definition.id, data: { position } })]
        )
      );
    } catch {
      // Error toast handled by the mutation hook.
    } finally {
      setMoving(false);
    }
  };
  return { move, moving };
};

/** Moving one of `definitions` up or down, editing it and deleting it. */
const RowActions = ({
  definitions,
  index,
  moving,
  onMove,
  onEdit,
  onDelete,
}: {
  definitions: PropertyDefinitionRead[];
  index: number;
  moving: boolean;
  onMove: (by: -1 | 1) => void;
  onEdit: () => void;
  onDelete: () => void;
}) => {
  const { t } = useTranslation(PROPERTY_NAMESPACES);
  const definition = definitions[index];
  const words = propertyWords(definition);
  return (
    <div className="inline-flex shrink-0 items-center gap-1">
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        onClick={() => onMove(-1)}
        disabled={moving || index === 0}
        aria-label={t("properties:manager.moveUp", { name: definition.name })}
      >
        <ArrowUp className="h-4 w-4" />
      </Button>
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        onClick={() => onMove(1)}
        disabled={moving || index === definitions.length - 1}
        aria-label={t("properties:manager.moveDown", { name: definition.name })}
      >
        <ArrowDown className="h-4 w-4" />
      </Button>
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        onClick={onEdit}
        aria-label={t(words.edit)}
      >
        <Pencil className="h-4 w-4" />
      </Button>
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        onClick={onDelete}
        aria-label={t(words.delete)}
      >
        <Trash2 className="h-4 w-4" />
      </Button>
    </div>
  );
};

/** Definitions as a table: name, type, options and color, and with
 *  `canEdit` the row actions; with `selection`, a box to tick each. */
const DefinitionTable = ({
  definitions,
  canEdit,
  selection,
  moving,
  onMove,
  onEdit,
  onDelete,
}: {
  definitions: PropertyDefinitionRead[];
  canEdit: boolean;
  selection?: { selected: ReadonlySet<number>; toggle: (id: number, on: boolean) => void };
  moving: boolean;
  onMove: (index: number, by: -1 | 1) => void;
  onEdit: (definition: PropertyDefinitionRead) => void;
  onDelete: (definition: PropertyDefinitionRead) => void;
}) => {
  const { t } = useTranslation(PROPERTY_NAMESPACES);
  return (
    <div className="overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            {canEdit && selection ? <TableHead className="w-10" /> : null}
            <TableHead>{t("properties:manager.nameLabel")}</TableHead>
            <TableHead>{t("properties:manager.typeLabel")}</TableHead>
            <TableHead>{t("properties:manager.optionsLabel")}</TableHead>
            <TableHead>{t("properties:manager.colorLabel")}</TableHead>
            {canEdit ? <TableHead className="w-40 text-right" /> : null}
          </TableRow>
        </TableHeader>
        <TableBody>
          {definitions.map((definition, index) => {
            const optionCount = definition.options?.length ?? 0;
            const Icon = iconForPropertyType(definition.type);
            return (
              <TableRow key={definition.id}>
                {canEdit && selection ? (
                  <TableCell>
                    <Checkbox
                      checked={selection.selected.has(definition.id)}
                      onCheckedChange={(checked) =>
                        selection.toggle(definition.id, checked === true)
                      }
                      aria-label={t("properties:manager.select", { name: definition.name })}
                    />
                  </TableCell>
                ) : null}
                <TableCell className="font-medium">{definition.name}</TableCell>
                <TableCell>
                  <span className="inline-flex items-center gap-2">
                    <Icon className="h-4 w-4 text-muted-foreground" aria-hidden />
                    <span>{t(`properties:types.${definition.type}`)}</span>
                    {definition.currency ? (
                      <span className="text-muted-foreground text-xs">{definition.currency}</span>
                    ) : null}
                  </span>
                </TableCell>
                <TableCell>{optionCount > 0 ? optionCount : "—"}</TableCell>
                <TableCell>
                  {definition.color ? (
                    <span className="inline-flex items-center gap-2">
                      <span
                        aria-hidden
                        className="inline-block h-4 w-4 rounded-full border"
                        style={{ backgroundColor: colorCss(definition.color) }}
                      />
                      <span className="font-mono text-muted-foreground text-xs uppercase">
                        {definition.color}
                      </span>
                    </span>
                  ) : (
                    "—"
                  )}
                </TableCell>
                {canEdit ? (
                  <TableCell className="text-right">
                    <RowActions
                      definitions={definitions}
                      index={index}
                      moving={moving}
                      onMove={(by) => onMove(index, by)}
                      onEdit={() => onEdit(definition)}
                      onDelete={() => onDelete(definition)}
                    />
                  </TableCell>
                ) : null}
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
};

/**
 * A project's or a collection's properties, to reorder, edit and delete, and
 * New property: as a table in a project's Settings › Properties, or, given a
 * `placement`, as its layout editor's narrow list, each with where it shows.
 * Without `canManage` it lists them and changes nothing.
 */
const OwnerProperties = ({
  initiativeId,
  owner,
  canManage,
  placement,
}: {
  initiativeId: number;
  owner: MetadataOwner;
  canManage: boolean;
  placement?: (definition: PropertyDefinitionRead) => string;
}) => {
  const { t, i18n } = useTranslation(PROPERTY_NAMESPACES);
  const words = WORDS[owner.kind];
  const propertiesQuery = useProperties({ owner });
  const { move, moving } = useMoveDefinition();
  const [editing, setEditing] = useState<{ definition?: PropertyDefinitionRead } | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<PropertyDefinitionRead | null>(null);

  const definitions = useMemo(() => {
    const byName = collator(i18n.language);
    return [...(propertiesQuery.data ?? [])].sort((a, b) =>
      a.position !== b.position ? a.position - b.position : byName.compare(a.name, b.name)
    );
  }, [propertiesQuery.data, i18n.language]);

  let list: ReactNode;
  if (propertiesQuery.isLoading) {
    list = (
      <SkeletonRegion>
        <ListSkeleton rows={3} avatar={false} />
      </SkeletonRegion>
    );
  } else if (definitions.length === 0) {
    list = <p className="text-muted-foreground text-sm">{t(words.none)}</p>;
  } else if (!placement) {
    list = (
      <DefinitionTable
        definitions={definitions}
        canEdit={canManage}
        moving={moving}
        onMove={(index, by) => void move(definitions, index, by)}
        onEdit={(definition) => setEditing({ definition })}
        onDelete={setDeleteTarget}
      />
    );
  } else {
    list = (
      <ul className="divide-y rounded-md border text-sm">
        {definitions.map((definition, index) => {
          const Icon = iconForPropertyType(definition.type);
          return (
            <li key={definition.id} className="space-y-1 px-3 py-2">
              <div className="flex items-center gap-2">
                <Icon
                  className="h-4 w-4 shrink-0 text-muted-foreground"
                  aria-label={t(`properties:types.${definition.type}`)}
                  role="img"
                />
                <span className="min-w-0 flex-1 truncate font-medium">{definition.name}</span>
                {canManage ? (
                  <RowActions
                    definitions={definitions}
                    index={index}
                    moving={moving}
                    onMove={(by) => void move(definitions, index, by)}
                    onEdit={() => setEditing({ definition })}
                    onDelete={() => setDeleteTarget(definition)}
                  />
                ) : null}
              </div>
              <p className="text-muted-foreground text-xs">{placement(definition)}</p>
            </li>
          );
        })}
      </ul>
    );
  }

  const dialogs = (
    <>
      <PropertyDialog
        open={editing !== null}
        definition={editing?.definition}
        initiativeId={initiativeId}
        owner={owner}
        position={definitions.length}
        onClose={() => setEditing(null)}
      />
      <PropertyDeleteDialog definition={deleteTarget} onClose={() => setDeleteTarget(null)} />
    </>
  );
  if (!placement) {
    return (
      <SettingsSection
        description={t(words.description)}
        action={
          canManage ? (
            <Button onClick={() => setEditing({})}>
              <Plus className="h-4 w-4" />
              {t(words.create)}
            </Button>
          ) : null
        }
      >
        {list}
        {dialogs}
      </SettingsSection>
    );
  }
  return (
    <div className="space-y-4">
      <p className="text-muted-foreground text-sm">{t(words.description)}</p>
      {list}
      {canManage ? (
        <Button type="button" variant="outline" size="sm" onClick={() => setEditing({})}>
          <Plus className="h-4 w-4" />
          {t(words.create)}
        </Button>
      ) : null}
      {dialogs}
    </div>
  );
};

/** Whether `definition` is a project's or a collection's property. */
const isToolProperty = (definition: PropertyDefinitionRead) =>
  definition.project_id !== null || definition.collection_id !== null;

/**
 * Initiative settings › Metadata: the initiative's metadata, then each of its
 * projects' and collections' properties under the owner's name. It lists what
 * the server lists, which is only the properties of the tools the reader may
 * edit, and offers what each group's `can_edit` allows: editing one,
 * reordering, deleting several at once, and promoting properties of one type
 * into one of the initiative's metadata. A project's or a collection's
 * properties are made in its layout editor; the initiative's metadata here.
 */
const InitiativeMetadata = ({ initiativeId }: { initiativeId: number }) => {
  const { t } = useTranslation(PROPERTY_NAMESPACES);
  const groupsQuery = usePropertyGroups(initiativeId);
  const { move, moving } = useMoveDefinition();
  const deleteMany = useDeleteProperties();

  const [editing, setEditing] = useState<{ definition?: PropertyDefinitionRead } | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<PropertyDefinitionRead | null>(null);
  const [selected, setSelected] = useState<ReadonlySet<number>>(() => new Set());
  const [askingDelete, setAskingDelete] = useState(false);
  const [promoting, setPromoting] = useState(false);

  const groups = groupsQuery.data?.groups ?? [];
  const metadataGroup = groups.find((group) => group.owner === "initiative");
  const toolGroups = groups.filter((group) => group.owner !== "initiative");
  // What is selected, of what is still listed.
  const chosen = groups.flatMap((group) =>
    group.definitions.filter((definition) => selected.has(definition.id))
  );
  const bulkPreview = useDeletePreview(
    initiativeId,
    askingDelete ? chosen.map((definition) => definition.id) : []
  );
  const promotable =
    chosen.length > 0 &&
    chosen.every(
      (definition) =>
        isToolProperty(definition) &&
        definition.type === chosen[0].type &&
        definition.currency === chosen[0].currency
    );

  const toggle = (id: number, on: boolean) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });

  const handleDeleteSelected = async () => {
    try {
      await deleteMany.mutateAsync({
        initiative_id: initiativeId,
        ids: chosen.map((definition) => definition.id),
      });
      toast.success(t("properties:manager.bulkDeleted", { count: chosen.length }));
      setSelected(new Set());
      setAskingDelete(false);
    } catch {
      // Error toast handled by the mutation hook.
    }
  };

  const table = ({ definitions, can_edit: canEdit }: PropertyDefinitionGroup) => (
    <DefinitionTable
      definitions={definitions}
      canEdit={canEdit}
      selection={{ selected, toggle }}
      moving={moving}
      onMove={(index, by) => void move(definitions, index, by)}
      onEdit={(definition) => setEditing({ definition })}
      onDelete={setDeleteTarget}
    />
  );

  if (groupsQuery.isLoading) {
    return (
      <SkeletonRegion>
        <ListSkeleton rows={3} avatar={false} />
      </SkeletonRegion>
    );
  }

  return (
    <div className="space-y-6">
      {chosen.length > 0 ? (
        <div
          role="toolbar"
          aria-label={t("properties:manager.selected", { count: chosen.length })}
          className="flex flex-wrap items-center gap-2 rounded-md border bg-muted/40 p-2"
        >
          <span className="px-1 font-medium text-sm">
            {t("properties:manager.selected", { count: chosen.length })}
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={!promotable}
            onClick={() => setPromoting(true)}
          >
            <ArrowUpToLine className="h-4 w-4" />
            {t("properties:manager.promote")}
          </Button>
          <Button
            type="button"
            variant="destructive"
            size="sm"
            onClick={() => setAskingDelete(true)}
          >
            <Trash2 className="h-4 w-4" />
            {t("common:delete")}
          </Button>
          <Button type="button" variant="ghost" size="sm" onClick={() => setSelected(new Set())}>
            {t("common:clear")}
          </Button>
          {!promotable ? (
            <p className="basis-full px-1 text-muted-foreground text-xs">
              {t("properties:manager.promoteHint")}
            </p>
          ) : null}
        </div>
      ) : null}

      {metadataGroup ? (
        <SettingsSection
          description={t("properties:manager.description")}
          action={
            metadataGroup.can_edit ? (
              <Button onClick={() => setEditing({})}>
                <Plus className="h-4 w-4" />
                {t("properties:manager.newDefinition")}
              </Button>
            ) : null
          }
        >
          {metadataGroup.definitions.length === 0 ? (
            <p className="text-muted-foreground text-sm">{t("properties:noMetadata")}</p>
          ) : (
            table(metadataGroup)
          )}
        </SettingsSection>
      ) : null}

      <SettingsSection
        title={t("properties:manager.toolsTitle")}
        description={t("properties:manager.toolsDescription")}
        contentClassName="space-y-6"
      >
        {toolGroups.length === 0 ? (
          <p className="text-muted-foreground text-sm">{t("properties:manager.noTools")}</p>
        ) : (
          toolGroups.map((group) => (
            <section
              key={`${group.owner}:${group.owner_id}`}
              aria-label={group.name ?? undefined}
              className="space-y-2"
            >
              <h3 className="flex flex-wrap items-center gap-2 font-medium text-sm">
                {group.name}
                <Badge variant="secondary">
                  {t(`properties:manager.owner.${group.owner as "project" | "collection"}`)}
                </Badge>
              </h3>
              {table(group)}
            </section>
          ))
        )}
      </SettingsSection>

      <PropertyDialog
        open={editing !== null}
        definition={editing?.definition}
        initiativeId={initiativeId}
        position={metadataGroup?.definitions.length ?? 0}
        onClose={() => setEditing(null)}
      />
      <PropertyDeleteDialog definition={deleteTarget} onClose={() => setDeleteTarget(null)} />
      <ConfirmDialog
        open={askingDelete}
        onOpenChange={setAskingDelete}
        title={t("properties:manager.bulkDeleteTitle", { count: chosen.length })}
        description={
          <DeleteBody
            body={t("properties:manager.bulkDeleteBody")}
            preview={bulkPreview}
            fields={chosen.length}
          />
        }
        confirmLabel={t("common:delete")}
        onConfirm={() => void handleDeleteSelected()}
        isLoading={deleteMany.isPending}
        confirmDisabled={!previewSettled(bulkPreview)}
        destructive
      />
      <PromoteDialog
        open={promoting}
        initiativeId={initiativeId}
        sources={promotable ? chosen : []}
        metadata={metadataGroup?.definitions ?? []}
        onClose={() => setPromoting(false)}
        onPromoted={() => {
          setPromoting(false);
          setSelected(new Set());
        }}
      />
    </div>
  );
};

/**
 * The property manager. Given no `owner`, Initiative settings › Metadata
 * (``/settings/properties``): the initiative's metadata and every project's
 * and collection's properties the reader may edit. Given an `owner`, that
 * project's or collection's properties: a project's Settings › Properties,
 * or with a `placement`, the layout editor's panel, each with where it
 * shows.
 */
export const InitiativeSettingsPropertiesTab = ({
  initiativeId,
  owner,
  canManage = true,
  placement,
}: {
  initiativeId: number;
  owner?: MetadataOwner;
  /** With an `owner`: whether the request may change its properties. */
  canManage?: boolean;
  /** With an `owner`: where a property shows, said under its name. */
  placement?: (definition: PropertyDefinitionRead) => string;
}) =>
  owner ? (
    <OwnerProperties
      initiativeId={initiativeId}
      owner={owner}
      canManage={canManage}
      placement={placement}
    />
  ) : (
    <InitiativeMetadata initiativeId={initiativeId} />
  );
