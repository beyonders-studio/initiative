import { MoreHorizontal, Tag as TagIcon } from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type InitiativeRead,
  MetadataType,
  type TagRead,
} from "@/api/generated/initiativeAPI.schemas";
import { useCanManageTag } from "@/hooks/useCanManageTag";
import { useDeleteTag, useMergeTag, useTagMovePreview, useUpdateTag } from "@/hooks/useTags";
import { onThing } from "@/lib/tags";
import { buildTagTree, type TagTreeNode } from "@/lib/tagTree";
import { Button } from "@/ui/button";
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
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { colorCss } from "@/ui/lib/colors";
import { collator } from "@/ui/lib/intl";
import { cn } from "@/ui/lib/utils";
import {
  DefinitionFields,
  definitionProblem,
  type TagSettings,
} from "@/ui/properties/NewPropertyForm";
import { holdsChoices, normalizeOptionList } from "@/ui/properties/propertyHelpers";
import { iconForPropertyType } from "@/ui/properties/propertyTypeIcons";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/ui/table";

/** The community's level in a level picker. */
const COMMUNITY = "community";
/** How far "a/b" indents, deeper ones sitting at the last. */
const INDENT = ["", "pl-6", "pl-10", "pl-14"];

/** A tree's nodes in the order shown, each with how deep it sits. */
const rowsOf = (nodes: TagTreeNode[], depth = 0): { node: TagTreeNode; depth: number }[] =>
  nodes.flatMap((node) => [{ node, depth }, ...rowsOf(node.children, depth + 1)]);

type MovePreview = ReturnType<typeof useTagMovePreview>;

/** What moving or merging a tag to `place` takes it off, once that is known,
 *  or that it could not be found out, with a way to ask again. */
const Leaving = ({ preview, place }: { preview: MovePreview; place: string }) => {
  const { t } = useTranslation(["tags", "common"]);
  if (preview.isError && !preview.isFetching) {
    return (
      <p className="text-muted-foreground text-sm">
        {t("settings.previewError")}{" "}
        <Button
          type="button"
          variant="link"
          size="sm"
          className="h-auto p-0"
          onClick={() => void preview.refetch()}
        >
          {t("common:tryAgain")}
        </Button>
      </p>
    );
  }
  if (!preview.isSuccess || preview.isFetching) return null;
  const count = preview.data.leaving;
  return (
    <p className={cn("text-sm", count > 0 ? "text-destructive" : "text-muted-foreground")}>
      {count > 0
        ? t("settings.leaving", { count, place })
        : t("settings.nothingLeaving", { place })}
    </p>
  );
};

/** Whether a move or merge may be confirmed: once what it takes off is
 *  known, which a place outside an initiative never takes. */
const settled = (preview: MovePreview, asked: boolean) =>
  !asked || (preview.isSuccess && !preview.isFetching);

/** A tag's name, colour, and what its type takes, saved as one change. */
const TagEditDialog = ({ tag, onClose }: { tag: TagRead | null; onClose: () => void }) => {
  const { t } = useTranslation(["tags", "properties", "common"]);
  const updateTag = useUpdateTag();
  const [name, setName] = useState("");
  const [color, setColor] = useState("");
  const [settings, setSettings] = useState<TagSettings>({ type: null });
  const [shown, setShown] = useState<TagRead | null>(null);
  if (shown !== tag) {
    setShown(tag);
    if (tag) {
      setName(tag.name);
      setColor(tag.color);
      setSettings({
        type: tag.type,
        options: tag.options,
        currency: tag.currency,
        counter: tag.counter,
      });
    }
  }
  const trimmed = name.trim();
  const canSave = trimmed !== "" && definitionProblem(settings) === null;

  const save = async () => {
    if (!tag || !canSave) return;
    try {
      await updateTag.mutateAsync({
        tagId: tag.id,
        data: {
          name: trimmed,
          color,
          ...(holdsChoices(tag) ? { options: normalizeOptionList(settings.options ?? []) } : {}),
          ...(tag.type === MetadataType.currency ? { currency: settings.currency } : {}),
          ...(tag.type === MetadataType.counter ? { counter: settings.counter } : {}),
        },
      });
      onClose();
    } catch {
      // Error toast handled by the mutation hook.
    }
  };

  return (
    <Dialog open={tag !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{t("manage.editTagTitle")}</DialogTitle>
        </DialogHeader>
        <div className="space-y-4">
          <DefinitionFields
            name={
              <Field label={t("properties:manager.nameLabel")}>
                <Input
                  value={name}
                  maxLength={100}
                  onChange={(event) => setName(event.target.value)}
                  autoFocus
                />
              </Field>
            }
            value={settings}
            onChange={setSettings}
            // What it holds is kept; what that takes may change.
            types={[settings.type]}
            optionColors
          />
          <Field label={t("manage.color")}>
            <ColorPickerPopover
              required
              value={color}
              onChange={setColor}
              triggerLabel={t("manage.color")}
            />
          </Field>
        </div>
        <DialogFooter
          submitLabel={t("common:save")}
          pendingLabel={t("detail.saving")}
          onSubmit={() => void save()}
          pending={updateTag.isPending}
          disabled={!canSave}
        />
      </DialogContent>
    </Dialog>
  );
};

/** Moving a tag to another level the reader sets up, told first what
 *  moving it into an initiative takes it off. */
const TagMoveDialog = ({
  tag,
  places,
  levelName,
  onClose,
}: {
  tag: TagRead | null;
  /** The levels it may go to: `null` for the community, else an initiative. */
  places: (number | null)[];
  levelName: (level: number | null) => string;
  onClose: () => void;
}) => {
  const { t } = useTranslation(["tags", "common"]);
  const updateTag = useUpdateTag();
  const [to, setTo] = useState("");
  const [shown, setShown] = useState<TagRead | null>(null);
  if (shown !== tag) {
    setShown(tag);
    setTo("");
  }
  const target = to === "" ? undefined : to === COMMUNITY ? null : Number(to);
  const into = typeof target === "number" ? target : null;
  const preview = useTagMovePreview(tag?.id ?? 0, tag ? into : null);
  const ready = target !== undefined && settled(preview, into !== null);

  const move = async () => {
    if (!tag || !ready) return;
    try {
      await updateTag.mutateAsync({
        tagId: tag.id,
        data: target === null ? { to_community: true } : { initiative_id: target },
      });
      onClose();
    } catch {
      // Error toast handled by the mutation hook.
    }
  };

  return (
    <Dialog open={tag !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t("settings.moveTitle", { name: tag?.name ?? "" })}</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <Field label={t("settings.moveTo")}>
            <Select value={to} onValueChange={setTo}>
              <SelectTrigger>
                <SelectValue placeholder={t("settings.pickPlace")} />
              </SelectTrigger>
              <SelectContent>
                {places.map((place) => (
                  <SelectItem
                    key={place ?? COMMUNITY}
                    value={place === null ? COMMUNITY : String(place)}
                  >
                    {levelName(place)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>
          {target === null ? (
            <p className="text-muted-foreground text-sm">{t("settings.toCommunity")}</p>
          ) : into !== null ? (
            <Leaving preview={preview} place={levelName(into)} />
          ) : null}
        </div>
        <DialogFooter
          submitLabel={t("settings.moveSubmit")}
          pendingLabel={t("detail.saving")}
          onSubmit={() => void move()}
          pending={updateTag.isPending}
          disabled={!ready}
        />
      </DialogContent>
    </Dialog>
  );
};

/** Merging a tag into another holding the same kind of value, told first
 *  what it comes off by going to the other's level. */
const TagMergeDialog = ({
  tag,
  candidates,
  levelName,
  onClose,
}: {
  tag: TagRead | null;
  /** The tags the reader sets up, of which those like it may take it. */
  candidates: TagRead[];
  levelName: (level: number | null) => string;
  onClose: () => void;
}) => {
  const { t } = useTranslation(["tags", "common"]);
  const mergeTag = useMergeTag();
  const [to, setTo] = useState("");
  const [shown, setShown] = useState<TagRead | null>(null);
  if (shown !== tag) {
    setShown(tag);
    setTo("");
  }
  const like = tag
    ? candidates.filter(
        (each) => each.id !== tag.id && each.type === tag.type && each.currency === tag.currency
      )
    : [];
  const into = like.find((each) => String(each.id) === to);
  // Into another initiative's tag, it comes off what is outside that one.
  const crosses =
    into !== undefined && into.initiative_id !== null && into.initiative_id !== tag?.initiative_id;
  const preview = useTagMovePreview(tag?.id ?? 0, crosses ? into.initiative_id : null);
  const ready = into !== undefined && settled(preview, crosses);

  const merge = async () => {
    if (!tag || !into || !ready) return;
    try {
      await mergeTag.mutateAsync({ tagId: tag.id, into: into.id });
      onClose();
    } catch {
      // Error toast handled by the mutation hook.
    }
  };

  return (
    <Dialog open={tag !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t("settings.mergeTitle", { name: tag?.name ?? "" })}</DialogTitle>
          {into ? (
            <DialogDescription>
              {t("settings.mergeBody", { name: tag?.name ?? "", into: into.name })}
            </DialogDescription>
          ) : null}
        </DialogHeader>
        {like.length === 0 ? (
          <p className="text-muted-foreground text-sm">{t("settings.mergeNone")}</p>
        ) : (
          <div className="space-y-3">
            <Field label={t("settings.mergeInto")}>
              <Select value={to} onValueChange={setTo}>
                <SelectTrigger>
                  <SelectValue placeholder={t("settings.pickTag")} />
                </SelectTrigger>
                <SelectContent>
                  {like.map((each) => (
                    <SelectItem key={each.id} value={String(each.id)}>
                      {each.name}
                      <span className="text-muted-foreground">
                        {" "}
                        · {levelName(each.initiative_id)}
                      </span>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            {crosses ? <Leaving preview={preview} place={levelName(into.initiative_id)} /> : null}
          </div>
        )}
        <DialogFooter
          submitLabel={t("settings.mergeSubmit")}
          pendingLabel={t("detail.saving")}
          onSubmit={() => void merge()}
          pending={mergeTag.isPending}
          disabled={!ready}
          destructive
        />
      </DialogContent>
    </Dialog>
  );
};

/**
 * Tags as settings list them: the community's, then each initiative's under
 * its name where they come from more than one level, "a/b" nested, each with
 * its colour, what it holds and how many things carry it. Whoever sets up a
 * tag's level may edit it (its name, colour and what its type takes), move it
 * to another level they set up, merge it into one like it, and trash it; the
 * server refuses anyone else, so they are shown none of it.
 */
export const TagSettingsTree = ({
  tags,
  initiatives,
  empty,
}: {
  /** The tags to list. */
  tags: TagRead[];
  /** The reader's initiatives, or every one for an admin: their names, and
   *  where a tag may be moved. */
  initiatives: InitiativeRead[];
  /** What is said when there are no tags. */
  empty: string;
}) => {
  const { t, i18n } = useTranslation(["tags", "properties", "common"]);
  const canManage = useCanManageTag(initiatives);
  const deleteTag = useDeleteTag();
  const [editing, setEditing] = useState<TagRead | null>(null);
  const [moving, setMoving] = useState<TagRead | null>(null);
  const [merging, setMerging] = useState<TagRead | null>(null);
  const [trashing, setTrashing] = useState<TagRead | null>(null);

  const names = useMemo(
    () => new Map(initiatives.map((initiative) => [initiative.id, initiative.name])),
    [initiatives]
  );
  const levelName = (level: number | null) =>
    level === null ? t("picker.community") : (names.get(level) ?? "");

  const byId = useMemo(() => new Map(tags.map((tag) => [tag.id, tag])), [tags]);
  const levels = useMemo(() => {
    const byLevel = new Map<number | null, TagRead[]>();
    for (const tag of tags) {
      const level = byLevel.get(tag.initiative_id) ?? [];
      level.push(tag);
      byLevel.set(tag.initiative_id, level);
    }
    const byName = collator(i18n.language);
    const nameOf = (level: number | null) => (level === null ? "" : (names.get(level) ?? ""));
    return [...byLevel]
      .sort(([a], [b]) => (a === null ? -1 : b === null ? 1 : byName.compare(nameOf(a), nameOf(b))))
      .map(([level, listed]) => ({
        level,
        rows: rowsOf(buildTagTree(listed.map((tag) => onThing(tag)))),
      }));
  }, [tags, names, i18n.language]);

  // Where the reader may put a tag: the levels they set up.
  const places = [null, ...initiatives.map((initiative) => initiative.id)].filter((level) =>
    canManage({ initiative_id: level })
  );

  if (tags.length === 0) {
    return <p className="text-muted-foreground text-sm">{empty}</p>;
  }

  const actions = (tag: TagRead) => (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          aria-label={t("settings.actions", { name: tag.name })}
        >
          <MoreHorizontal className="h-4 w-4" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem onSelect={() => setEditing(tag)}>{t("common:edit")}</DropdownMenuItem>
        {places.some((place) => place !== tag.initiative_id) ? (
          <DropdownMenuItem onSelect={() => setMoving(tag)}>{t("settings.move")}</DropdownMenuItem>
        ) : null}
        <DropdownMenuItem onSelect={() => setMerging(tag)}>{t("settings.merge")}</DropdownMenuItem>
        <DropdownMenuItem className="text-destructive" onSelect={() => setTrashing(tag)}>
          {t("detail.delete")}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );

  return (
    <div className="space-y-6">
      {levels.map(({ level, rows }) => (
        <section
          key={level ?? COMMUNITY}
          aria-label={levels.length > 1 ? levelName(level) : undefined}
          className="space-y-2"
        >
          {levels.length > 1 ? <h3 className="font-medium text-sm">{levelName(level)}</h3> : null}
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("properties:manager.nameLabel")}</TableHead>
                  <TableHead>{t("properties:manager.typeLabel")}</TableHead>
                  <TableHead className="text-right">{t("settings.uses")}</TableHead>
                  <TableHead className="w-12" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map(({ node, depth }) => {
                  const tag = node.tag ? byId.get(node.tag.id) : undefined;
                  const Icon = tag?.type ? iconForPropertyType(tag.type) : TagIcon;
                  return (
                    <TableRow key={node.fullPath}>
                      <TableCell className={cn("font-medium", INDENT[Math.min(depth, 3)])}>
                        <span className="inline-flex items-center gap-2">
                          <span
                            aria-hidden
                            className="h-3 w-3 shrink-0 rounded-full"
                            style={{
                              backgroundColor: colorCss(tag?.color) ?? "var(--muted-foreground)",
                            }}
                          />
                          {node.segment}
                        </span>
                      </TableCell>
                      <TableCell>
                        {tag ? (
                          <span className="inline-flex items-center gap-2">
                            <Icon className="h-4 w-4 text-muted-foreground" aria-hidden />
                            {t(tag.type ? `properties:types.${tag.type}` : "properties:types.none")}
                            {tag.currency ? (
                              <span className="text-muted-foreground text-xs">{tag.currency}</span>
                            ) : null}
                          </span>
                        ) : null}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{tag?.uses}</TableCell>
                      <TableCell className="text-right">
                        {tag && canManage(tag) ? actions(tag) : null}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
        </section>
      ))}

      <TagEditDialog tag={editing} onClose={() => setEditing(null)} />
      <TagMoveDialog
        tag={moving}
        places={places.filter((place) => place !== moving?.initiative_id)}
        levelName={levelName}
        onClose={() => setMoving(null)}
      />
      <TagMergeDialog
        tag={merging}
        candidates={tags.filter(canManage)}
        levelName={levelName}
        onClose={() => setMerging(null)}
      />
      <ConfirmDialog
        open={trashing !== null}
        onOpenChange={(open) => !open && setTrashing(null)}
        title={t("detail.deleteTitle")}
        description={t("detail.deleteDescription", { name: trashing?.name ?? "" })}
        confirmLabel={t("detail.delete")}
        destructive
        isLoading={deleteTag.isPending}
        onConfirm={() =>
          trashing &&
          void deleteTag.mutateAsync(trashing.id).then(
            () => setTrashing(null),
            () => {
              // Error toast handled by the mutation hook.
            }
          )
        }
      />
    </div>
  );
};
