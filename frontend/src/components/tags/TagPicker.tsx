import { Tag as TagIcon } from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { TagSummary } from "@/api/generated/initiativeAPI.schemas";
import { useInitiatives } from "@/hooks/useInitiatives";
import { useCreateTag, useTags } from "@/hooks/useTags";
import { DEFAULT_COLOR } from "@/lib/initiativeColors";
import { heldKeys, onThing, pickedTags, tagRows } from "@/lib/tags";
import { Button, buttonVariants } from "@/ui/button";
import { ColorPickerPopover } from "@/ui/color-picker-popover";
import { Combobox } from "@/ui/combobox";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { colorCss } from "@/ui/lib/colors";
import { cn } from "@/ui/lib/utils";
import {
  DefinitionFields,
  definitionProblem,
  PROPERTY_TYPES,
  type TagSettings,
} from "@/ui/properties/NewPropertyForm";
import { normalizeOptionList } from "@/ui/properties/propertyHelpers";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/ui/select";

import { TagBadge } from "./TagBadge";

const DEFAULT_TAG_COLORS = [
  DEFAULT_COLOR, // Indigo
  "#8B5CF6", // Violet
  "#EC4899", // Pink
  "#EF4444", // Red
  "#F97316", // Orange
  "#EAB308", // Yellow
  "#22C55E", // Green
  "#14B8A6", // Teal
  "#0EA5E9", // Sky
  "#6B7280", // Gray
];

/** What a tag may hold, "No value" first. */
export const TAG_TYPES = [null, ...PROPERTY_TYPES];

/** The level a tag is made at: the community's, or an initiative's. */
const COMMUNITY = "community";

interface TagPickerProps {
  /** Ties the trigger to a `<Label htmlFor>`. A `combobox` takes no accessible
   *  name from its own contents, so without this the control is unnamed. */
  id?: string;
  selectedTags: TagSummary[];
  onChange: (tags: TagSummary[]) => void;
  /** The initiative of what is tagged: the community's tags and its own are
   *  listed, and a tag made here may be its. Left out, every tag the reader
   *  sees, under each one's level. */
  initiativeId?: number | null;
  placeholder?: string;
  disabled?: boolean;
  className?: string;
  /** "default" shows tag badges in trigger, "filter" matches Select styling */
  variant?: "default" | "filter";
  /** Whether a choice tag is a row per choice. A filter by the tags carried,
   *  or a list of tags to take off, has each tag once; by default only the
   *  "default" variant has choices. */
  choices?: boolean;
}

/**
 * The tags to pick, one click a row: a tag, or each choice of a dropdown tag
 * ("Approval: Draft"), which replaces another choice of a single-choice tag.
 * Rows sit under their level, the community's then each initiative's, where
 * there is more than one. A tag made here asks its name, what it holds, its
 * level and its colour: the community's for one that holds nothing, the
 * initiative's for one that holds a value, until another is picked.
 */
export function TagPicker({
  id,
  selectedTags,
  onChange,
  initiativeId,
  placeholder,
  disabled = false,
  className,
  variant = "default",
  choices = variant === "default",
}: TagPickerProps) {
  const { t } = useTranslation(["tags", "common"]);
  const resolvedPlaceholder = placeholder ?? t("picker.defaultPlaceholder");
  // The new tag's name while it is being made, in place of the list.
  const [newTagName, setNewTagName] = useState<string | null>(null);
  const [newTagColor, setNewTagColor] = useState(DEFAULT_TAG_COLORS[0]);
  const [settings, setSettings] = useState<TagSettings>({ type: null });
  // Picked by hand; until then, it follows what the tag holds.
  const [level, setLevel] = useState<string | null>(null);

  const { data: listed = [], isLoading } = useTags({ initiativeId });
  const { data: initiatives = [] } = useInitiatives();
  const createTagMutation = useCreateTag();

  const names = useMemo(
    () => new Map(initiatives.map((initiative) => [initiative.id, initiative.name])),
    [initiatives]
  );
  const rows = useMemo(() => tagRows(listed, choices), [listed, choices]);
  // A heading per level, where the list holds more than one.
  const levels = new Set(rows.map((row) => row.tag.initiative_id));
  const levelName = (initiative: number | null) =>
    initiative === null ? t("picker.community") : (names.get(initiative) ?? "");
  const madeAt =
    level ?? (initiativeId && settings.type !== null ? String(initiativeId) : COMMUNITY);

  const startCreating = (name: string) => {
    setNewTagName(name);
    setNewTagColor(DEFAULT_TAG_COLORS[Math.floor(Math.random() * DEFAULT_TAG_COLORS.length)]);
    setSettings({ type: null });
    setLevel(null);
  };

  const name = newTagName?.trim() ?? "";
  const canCreate = name !== "" && definitionProblem(settings) === null;
  const handleCreateTag = async () => {
    if (!canCreate) return;
    const { type, options, currency, counter } = settings;
    try {
      const newTag = await createTagMutation.mutateAsync({
        name,
        color: newTagColor,
        initiative_id: madeAt === COMMUNITY ? null : Number(madeAt),
        type,
        options: options ? normalizeOptionList(options) : null,
        currency,
        counter,
      });
      onChange([...selectedTags, onThing(newTag)]);
      setNewTagName(null);
    } catch {
      // Error is handled by the mutation
    }
  };

  return (
    <Combobox
      multiple
      id={id}
      className={className}
      items={rows.map((row) => ({
        value: row.key,
        label: row.label,
        group: levels.size > 1 ? levelName(row.tag.initiative_id) : undefined,
        icon: (
          <span
            className="h-3 w-3 rounded-full"
            style={{ backgroundColor: colorCss(row.tag.color) ?? "var(--muted-foreground)" }}
          />
        ),
      }))}
      value={heldKeys(selectedTags, choices)}
      onValueChange={(keys) => onChange(pickedTags(selectedTags, keys, listed, choices))}
      placeholder={resolvedPlaceholder}
      searchPlaceholder={t("picker.searchPlaceholder")}
      loading={isLoading}
      // A choice tag's rows are named for its choices, so a tag of the name
      // typed is looked for among the tags, not the rows.
      typedLabel={(typed) =>
        typed && !listed.some((tag) => tag.name.toLowerCase() === typed.toLowerCase())
          ? t("picker.createTag", { name: typed })
          : ""
      }
      onCreate={startCreating}
      onOpenChange={(open) => {
        if (!open) setNewTagName(null);
      }}
      disabled={disabled}
      trigger={
        variant === "default" ? (
          // Rendered as a div, not a button: the selected tags carry their own
          // "remove" buttons, which may not be nested inside a <button>.
          <div
            id={id}
            // biome-ignore lint/a11y/useAriaPropsForRole: the popover's trigger, which this is rendered as, sets aria-expanded
            role="combobox"
            tabIndex={disabled ? -1 : 0}
            aria-disabled={disabled}
            onKeyDown={(e) => {
              if (e.target !== e.currentTarget) return;
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                e.currentTarget.click();
              }
            }}
            className={cn(
              buttonVariants({ variant: "outline" }),
              "h-auto min-h-10 w-full cursor-pointer justify-start",
              disabled && "pointer-events-none opacity-50",
              selectedTags.length === 0 && "text-muted-foreground",
              className
            )}
          >
            <TagIcon className="h-4 w-4 shrink-0 opacity-50" />
            {selectedTags.length > 0 ? (
              <div className="flex min-w-0 flex-1 flex-wrap gap-1">
                {selectedTags.map((tag) => (
                  <TagBadge
                    key={tag.id}
                    tag={tag}
                    size="sm"
                    onRemove={() => onChange(selectedTags.filter((each) => each.id !== tag.id))}
                  />
                ))}
              </div>
            ) : (
              <span>{resolvedPlaceholder}</span>
            )}
          </div>
        ) : undefined
      }
    >
      {newTagName !== null ? (
        <div className="space-y-3 p-3">
          <div className="font-medium text-sm">{t("picker.createHeading")}</div>
          <DefinitionFields
            name={
              <Field label={t("picker.namePlaceholder")}>
                <Input
                  placeholder={t("picker.namePlaceholder")}
                  value={newTagName}
                  onChange={(e) => setNewTagName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      void handleCreateTag();
                    }
                  }}
                  autoFocus
                />
              </Field>
            }
            types={TAG_TYPES}
            value={settings}
            onChange={setSettings}
          />
          <div className="grid grid-cols-pair gap-3">
            <Field label={t("picker.level")}>
              <Select value={madeAt} onValueChange={setLevel}>
                <SelectTrigger>
                  <span className="truncate">
                    {levelName(madeAt === COMMUNITY ? null : Number(madeAt))}
                  </span>
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={COMMUNITY}>{levelName(null)}</SelectItem>
                  {initiativeId ? (
                    <SelectItem value={String(initiativeId)}>{levelName(initiativeId)}</SelectItem>
                  ) : null}
                </SelectContent>
              </Select>
            </Field>
            <Field label={t("manage.color")}>
              <ColorPickerPopover
                required
                value={newTagColor}
                onChange={setNewTagColor}
                triggerLabel={t("manage.color")}
              />
            </Field>
          </div>
          <div className="flex gap-2">
            <Button
              size="sm"
              className="flex-1"
              onClick={() => void handleCreateTag()}
              disabled={!canCreate || createTagMutation.isPending}
            >
              {createTagMutation.isPending ? t("picker.creating") : t("picker.create")}
            </Button>
            <Button size="sm" variant="outline" onClick={() => setNewTagName(null)}>
              {t("common:cancel")}
            </Button>
          </div>
        </div>
      ) : null}
    </Combobox>
  );
}
