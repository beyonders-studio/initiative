import type {
  PropertySummary,
  TagSummary,
  TagValueInput,
} from "@/api/generated/initiativeAPI.schemas";
import { usePropertyEnv } from "@/hooks/usePropertyEnv";
import { tagsIn } from "@/lib/tags";
import { FieldFrame, type ItemEdit, type ItemFieldSave, ReadField } from "@/ui/layouts/editing";
import { type ItemSaves, PropertyField, tagWrites } from "@/ui/layouts/fieldEditors";
import { PropertyValueCell } from "@/ui/properties/PropertyValueCell";
import {
  drawnWithValue,
  normalizePropertyValue,
  tagAsProperty,
} from "@/ui/properties/propertyHelpers";

import { TagBadgeList } from "./TagBadge";
import { TagPicker } from "./TagPicker";

type Holder = { properties?: PropertySummary[]; tags?: TagSummary[] | null };
type Patch = { tags?: TagValueInput[] | null };

const shownAsGiven = (properties: PropertySummary[]) => properties;

/** The picker of an item's tags that hold no value, and each choice it holds
 *  ("Approval: Draft"), saved the moment they are picked; the tags holding
 *  another value are kept, and taken off by their own rows. Clearing them
 *  offers Undo. */
export const TagChips = <I extends Holder, P extends Patch>({
  save,
  tags,
  initiativeId,
  placeholder,
  className,
}: {
  save: Pick<ItemFieldSave<I, P>, "save">;
  tags: TagSummary[];
  /** The item's initiative: its tags are offered beside the community's. */
  initiativeId?: number | null;
  placeholder?: string;
  className?: string;
}) => {
  const edit = (list: TagSummary[]): ItemEdit<I, P> => ({
    patch: { tags: tagsIn(list) } as P,
    shows: { tags: list } as Partial<I>,
  });
  return (
    <TagPicker
      selectedTags={tags.filter((tag) => !drawnWithValue(tag))}
      initiativeId={initiativeId}
      onChange={(picked) => {
        const kept = tags.filter(
          (tag) => drawnWithValue(tag) && !picked.some((each) => each.id === tag.id)
        );
        const next = [...picked, ...kept];
        void save.save(edit(next), next.length === 0 ? edit(tags) : undefined);
      }}
      placeholder={placeholder}
      className={className}
    />
  );
};

/** Each of an item's tags holding a value other than a choice, as a row with
 *  its value, saved on its own; read alone by a reader who cannot change it. */
export const TagValueRows = <I extends Holder, P extends Patch>({
  id,
  tags,
  saves: given,
  readOnly,
  initiativeId,
  canOpen,
  updatedAt,
}: {
  id: number;
  tags: TagSummary[];
  /** Its saves, which a label names: one tag's value's. */
  saves: Pick<ItemSaves<I, P>, "useSave">;
  readOnly: boolean;
  initiativeId?: number | null;
  /** Whose people a person tag may name: who can open the tool. */
  canOpen?: { tool: string; id: number | null | undefined };
  updatedAt?: string | null;
}) => {
  const env = usePropertyEnv({ initiativeId: initiativeId ?? null, enabled: !readOnly });
  const rows = tags.filter(drawnWithValue).sort((a, b) => a.name.localeCompare(b.name));
  if (readOnly) {
    return rows.map((tag) => (
      <ReadField key={tag.id} label={tag.name}>
        <PropertyValueCell summary={tagAsProperty(tag)} variant="cell" updatedAt={updatedAt} />
      </ReadField>
    ));
  }
  const saves = { useSave: given.useSave, useShown: shownAsGiven };
  return rows.map((tag) => {
    const property = tagAsProperty(tag);
    return (
      <PropertyField
        key={tag.id}
        saves={saves}
        id={id}
        properties={[]}
        tags={tags}
        readOnly={false}
        initiativeId={initiativeId}
        canOpen={canOpen}
        updatedAt={updatedAt}
        env={env}
        property={property}
        writes={tagWrites<I, P>(tags, tag, normalizePropertyValue(property))}
      />
    );
  });
};

/** An item's tags: {@link TagChips}, then {@link TagValueRows}. A reader who
 *  cannot change them sees the tags alone, and nothing where there are none. */
export const TagsField = <I extends Holder, P extends Patch>({
  id,
  label,
  tags,
  saves,
  readOnly,
  placeholder,
  initiativeId,
  canOpen,
  updatedAt,
  hideLabel = false,
}: {
  id: number;
  label: string;
  tags: TagSummary[];
  /** Its saves, which a label names: the tags', or one tag's value's. */
  saves: Pick<ItemSaves<I, P>, "useSave">;
  readOnly: boolean;
  placeholder?: string;
  initiativeId?: number | null;
  canOpen?: { tool: string; id: number | null | undefined };
  updatedAt?: string | null;
  /** Where a heading over it already names it. */
  hideLabel?: boolean;
}) => {
  const save = saves.useSave(label);
  const rows = (
    <TagValueRows
      id={id}
      tags={tags}
      saves={saves}
      readOnly={readOnly}
      initiativeId={initiativeId}
      canOpen={canOpen}
      updatedAt={updatedAt}
    />
  );
  if (readOnly) {
    const chips = tags.filter((tag) => !drawnWithValue(tag));
    return tags.length ? (
      <div className="space-y-2">
        {hideLabel ? null : <p className="font-medium text-sm">{label}</p>}
        {chips.length ? <TagBadgeList tags={chips} limit={chips.length} className="gap-2" /> : null}
        {rows}
      </div>
    ) : null;
  }
  return (
    <div className="space-y-3">
      <FieldFrame label={label} save={save} hideLabel={hideLabel}>
        <TagChips save={save} tags={tags} initiativeId={initiativeId} placeholder={placeholder} />
      </FieldFrame>
      {rows}
    </div>
  );
};
