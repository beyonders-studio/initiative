/**
 * A target's layouts as read: the ways it lists what it holds and its details,
 * each drawn as shipped until it is changed; and the changes a save makes to
 * them, each on its own.
 */

import type {
  DetailLayoutDefinitionInput,
  DetailLayoutDefinitionOutput,
  DetailLayoutRead,
  LayoutPreset,
  LayoutPresetName,
  ListLayoutDefinitionInput,
  ListLayoutRead,
  ListLayoutReadKind,
  SortDir,
} from "@/api/generated/initiativeAPI.schemas";

/** A field a list is ordered by, and which way. */
export interface SortField {
  field: string;
  dir?: SortDir;
}

/** A preset as a list's layout keeps it: its name (none for a shipped one no
 *  one renamed; a tool plug-in's shipped one's in each language it ships),
 *  its slug, and its tool's filters and sort, by the tool's own fields. */
export interface StoredPreset {
  name?: LayoutPresetName;
  slug: string;
  filters?: object;
  sort?: SortField[];
}

/** How a list draws what it lists, as kept, its presets (`P`) its tool's own. */
export type ListLayoutDefinition<P extends StoredPreset = StoredPreset> = Omit<
  ListLayoutDefinitionInput,
  "presets"
> & { presets?: P[] | null };

/** One of the ways a target lists what it holds, as read. */
export type ListView = Omit<ListLayoutRead, "definition"> & { definition: ListLayoutDefinition };

/** One kind of item's detail, as read: the kind (an Initiative tool's, or a
 *  plug-in's own), for a detail laid out per type which type's, and its
 *  layout, which is stored once it is changed. */
export interface DetailLayout {
  kind: string;
  task_type_id?: number | null;
  task_type_name?: string | null;
  definition: DetailLayoutDefinitionOutput;
  updated_at: string | null;
}

/** A target's layouts, as read. */
export interface LayoutSet {
  layouts: (ListView | DetailLayout)[];
}

/** The lists a tool plug-in declares for a table, as a target's views read:
 *  each drawn as shipped, the first the one a person starts on. Each person
 *  picks among them as among a built-in tool's. */
export const shippedLists = (
  lists: readonly (ListLayoutDefinition & { kind: ListLayoutReadKind })[]
): ListView[] =>
  lists.map(({ kind, ...definition }, index) => ({
    kind,
    is_default: index === 0,
    hidden: false,
    definition,
    updated_at: null,
  }));

/** What a definition sets, without what it leaves unset. */
export const setOf = <D extends object>(definition: D): Partial<D> =>
  Object.fromEntries(Object.entries(definition).filter(([, value]) => value != null)) as Partial<D>;

/** Lists drawn as shipped (`shipped`, the first the one a person starts on),
 *  each as its target's set has it: what a changed one sets over what it
 *  ships, whether it is hidden, and the one the target opens on. Without a
 *  set they are as shipped. */
export const laidOutLists = (shipped: readonly ListView[], set?: LayoutSet): ListView[] =>
  shipped.map((list) => {
    const read = listLayouts(set).find((each) => each.kind === list.kind);
    if (!read) return list;
    return {
      ...read,
      definition: read.updated_at
        ? { ...list.definition, ...setOf(read.definition) }
        : list.definition,
    };
  });

/** Whether a layout is one of the ways its target lists what it holds, as
 *  against a detail. */
export const isListLayout = (layout: ListView | DetailLayout): layout is ListView =>
  "is_default" in layout;

/** The ways a target lists what it holds, in the order its tool draws them,
 *  as the app's own set types them. */
export const listLayouts = <S extends LayoutSet>(
  set: S | undefined
): Extract<S["layouts"][number], ListView>[] =>
  (set?.layouts ?? []).filter((each): each is Extract<S["layouts"][number], ListView> =>
    isListLayout(each)
  );

/** One detail's layout as changed, or null where it is drawn as shipped. */
export const detailLayoutOf = (
  set: LayoutSet | undefined,
  kind: string,
  /** For a detail laid out per type (a project's task page), which type's. */
  taskTypeId?: number | null
): DetailLayoutDefinitionInput | null => {
  const layout = (set?.layouts ?? []).find(
    (each): each is DetailLayout =>
      !isListLayout(each) &&
      each.kind === kind &&
      (each.task_type_id ?? null) === (taskTypeId ?? null)
  );
  return layout?.updated_at ? (layout.definition as DetailLayoutDefinitionInput) : null;
};

/** One change to a target's layouts: one saved, one put back as shipped, or
 *  the list it opens on. A detail is changed by its kind (`K`), and a list
 *  saved with its presets (`P`): Initiative's tools' unless a plug-in's own
 *  are named. */
export type LayoutChange<
  K extends string = DetailLayoutRead["kind"],
  P extends StoredPreset = LayoutPreset,
> =
  | {
      save:
        | { kind: ListLayoutReadKind; definition: ListLayoutDefinition<P> }
        | { kind: K; task_type_id?: number | null; definition: DetailLayoutDefinitionInput };
    }
  | {
      reset: ListLayoutReadKind | K;
      /** For a detail laid out per type: which type's page. */
      taskTypeId?: number;
    }
  | { opensOn: ListLayoutReadKind };

/** Stores `changes`, in order, answering with the layouts as stored. A
 *  method, whose parameter TypeScript checks both ways: one that stores only
 *  Initiative's tools' layouts is taken where only theirs are laid out. */
export type SaveLayouts = {
  save(changes: LayoutChange<string, StoredPreset>[]): Promise<LayoutSet | undefined>;
}["save"];
