import { Laptop, Redo2, Smartphone, Tablet, Undo2, X } from "lucide-react";
import { type ReactNode, useEffect, useMemo, useReducer, useRef, useState } from "react";

import type {
  ColumnLimit,
  DetailLayoutDefinitionInput,
  LayoutGrouping,
  ListLayoutReadKind,
} from "@/api/generated/initiativeAPI.schemas";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { host } from "@/ui/host";
import {
  type DetailLayoutSpec,
  placedProperties,
  type StoredRegions,
  storedLayout,
} from "@/ui/layouts/detailLayout";
import {
  CARD_LISTS,
  cardOf,
  changeAt,
  columnsOf,
  dropAt,
  dropInto,
  HOLDERS,
  historyReducer,
  holdsPart,
  insertAt,
  LAYOUT_SELECTED,
  type ListLayout,
  type ListShape,
  moveNode,
  type NodePath,
  namedFields,
  nodeAt,
  type Place,
  pathAfterMove,
  pathAfterRemove,
  pathKey,
  type Selection,
  startHistory,
  withCard,
} from "@/ui/layouts/draft";
import type { PropertyEnv } from "@/ui/layouts/fieldEditors";
import { type FieldDef, type LayoutEnv, propertyFieldId } from "@/ui/layouts/fields";
import {
  detailLayoutOf,
  type LayoutChange,
  type LayoutSet,
  type ListLayoutDefinition,
  listLayouts,
  type SaveLayouts,
  type StoredPreset,
} from "@/ui/layouts/layoutSet";
import { listLayoutLooks } from "@/ui/layouts/looks";
import type { LayoutNode } from "@/ui/layouts/tree";
import { atLeast, useWidthClass } from "@/ui/lib/useWidthClass";
import type {
  FieldDisplay,
  PropertyDefinition,
  PropertyOwner,
} from "@/ui/properties/propertyHelpers";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectSeparator,
  SelectTrigger,
  SelectValue,
} from "@/ui/select";
import { ToggleGroup, ToggleGroupItem } from "@/ui/toggle-group";

import { CanvasFrame, type CanvasTools, type PreviewWidth } from "./CanvasFrame";
import {
  type Adders,
  AddPicker,
  DetailLayoutOutline,
  detailChoices,
  ListLayoutOutline,
  listChoices,
  type PickerForm,
  type PickerPlugin,
  partLabels,
} from "./LayoutOutline";
import type { EditablePresets } from "./LayoutPresets";
import { DetailLayoutSettings, LayoutProperties, ListLayoutSettings } from "./LayoutSettingsPanel";

const noop = () => {};

const NO_DEFINITIONS: never[] = [];

/** No fields: those of a list with nothing of its own to draw here. Where a
 *  list shows a property is its own card or columns, or its shape's, whatever
 *  plug-ins add, so that is read with none. */
const NO_FIELDS: ReadonlyMap<string, FieldDef> = new Map();

/** What the part edits change while nothing is open. */
const EMPTY_TREE: LayoutNode = { type: "layout", children: [] };

/** The shape of a list with nothing of its own to draw here: a calendar's,
 *  which offers its presets alone. */
const NO_SHAPE: ListShape = { card: { type: "card" }, columns: [], columnFields: new Set() };

const WIDTHS: { width: PreviewWidth; icon: typeof Laptop }[] = [
  { width: "desktop", icon: Laptop },
  { width: "tablet", icon: Tablet },
  { width: "phone", icon: Smartphone },
];

/** What can be done to the layout open in the editor. Each is one change to
 *  undo, and says what is selected after it. The part edits work on the open
 *  tree: a board's card, or the task's detail. */
export type LayoutEdits = {
  select: (selection: Selection) => void;
  /** The project opens on the open list. */
  makeDefault: () => void;
  /** Show the open list in the target's menu, or leave it out. */
  showList: (shown: boolean) => void;
  /** `to` is where the part is once moved. */
  movePart: (from: NodePath, to: NodePath) => void;
  removePart: (path: NodePath) => void;
  changePart: (path: NodePath, node: LayoutNode) => void;
  /** At `at`, or where the selection says. */
  addPart: (node: LayoutNode, at?: Place) => void;
  moveColumn: (from: number, to: number) => void;
  removeColumn: (field: string) => void;
  /** At `index`, or last. */
  addColumn: (field: string, index?: number) => void;
  /** The open list draws the scale `field` as `display`. */
  changeDisplay: (field: string, display: FieldDisplay) => void;
  /** The open list offers `presets`, in order. */
  changePresets: (presets: StoredPreset[]) => void;
  /** The open list offers `groupings`, in order, and starts grouped by
   *  `groupBy`, one of them, or not at all. */
  changeGroupings: (groupings: LayoutGrouping[], groupBy: string | null) => void;
  /** The open board limits these columns. */
  changeLimits: (limits: ColumnLimit[]) => void;
  /** The open layout goes back to the shipped one. */
  resetLayout: () => void;
};

/** What a target's lists draw the open one on the canvas with: it, its
 *  fields, the frame that marks its parts, and the edits that change it. */
export type ListPreview = {
  layout: ListLayout;
  fields: ReadonlyMap<string, FieldDef>;
  /** `list` drawn on the canvas, with `bar` above it: controls of the list's
   *  own, which, unlike it, are used. */
  frame: (list: ReactNode, bar?: ReactNode) => ReactNode;
  edits: LayoutEdits;
  /** A save is under way, and nothing changes until it answers. */
  locked: boolean;
};

/** What a target lists (a project's tasks, a collection's files): the
 *  fields its lists can show, what they draw as shipped, the open list drawn
 *  with the target's own items, and its settings. Its definitions (`D`) are
 *  an initiative's unless a plug-in's own are named; `fields` is a method,
 *  whose parameter TypeScript checks both ways, so the editor reads lists of
 *  any definitions alike. */
export type EditableLists<D extends PropertyDefinition = PropertyDefinition> = {
  /** Its fields, by id: the built-ins, the properties of `definitions`, and
   *  the plug-ins'. */
  fields(definitions: D[], plugins: FieldDef[]): Map<string, FieldDef>;
  /** What its lists draw as shipped: one shape for all, or each list's own. */
  shape: ListShape | ((kind: ListLayoutReadKind) => ListShape);
  /** The open list, its parts marked, drawn in `frame`; its scales as its
   *  `displays` say. */
  preview: (preview: ListPreview) => ReactNode;
  /** Whose properties a field made in the editor may be: the project's or the
   *  collection's. */
  owner?: PropertyOwner;
  /** What a list is, as a key: what its settings say of it. */
  help: (kind: ListLayoutReadKind) => string;
  /** A list's settings of the kind's own, after its presets. */
  settings?: (
    layout: ListLayout,
    fields: ReadonlyMap<string, FieldDef>,
    edits: LayoutEdits
  ) => ReactNode;
};

/** A kind of detail, as the editor lays it out, its definitions (`D`) an
 *  initiative's unless a plug-in's own are named; `fields` is a method, as
 *  {@link EditableLists}' is. */
export type EditableDetail<D extends PropertyDefinition = PropertyDefinition> = {
  spec: DetailLayoutSpec;
  /** For a page laid out per type of item, which type's, and its name, which
   *  `words.name` takes as `{{name}}`. */
  taskTypeId?: number;
  typeName?: string;
  /** What the editor says about it, as keys, each naming its namespace: its
   *  name, what it is, that it is as shipped, what its title and its fields
   *  are, and where its own parts' names (`parts`) and what each does
   *  (`partHelp`) are, as the start of their keys. */
  words: {
    name: string;
    help: string;
    shipped: string;
    titleHelp: string;
    hiddenHelp: string;
    parts: string;
  };
  /** Its fields, by id: the built-ins, and the plug-ins' where they draw on it. */
  fields(definitions: D[], plugins: FieldDef[]): Map<string, FieldDef>;
  /** The detail drawn with one of its own, laid out as `tree` says. */
  preview: (tree: LayoutNode) => ReactNode;
  /** The forms its page can ask people to fill in about the item: those the
   *  person laying it out can open. A detail without takes no form. */
  forms?: PickerForm[];
  /** Its item holds its tool's properties, as an event its calendar's. */
  properties?: boolean;
};

/** The plug-ins that draw on what is laid out: their fields, what an item's
 *  page draws of them until its layout is saved, each install's parts, and
 *  which of an install's parts a tree can still place. */
export type LayoutPlugins = {
  fields: FieldDef[];
  shipped: LayoutNode[];
  installs: PickerPlugin[];
  addable: (
    tree: LayoutNode,
    install: number,
    parts: PickerPlugin["parts"]
  ) => PickerPlugin["parts"];
};

const NO_PLUGINS: LayoutPlugins = { fields: [], shipped: [], installs: [], addable: () => [] };

/** What the editor knows a detail by: its kind, and for a page laid out per
 *  type of item, its type (`task:12`). What `initialKind` names. */
const detailKey = ({ spec, taskTypeId }: EditableDetail<PropertyDefinition>): string =>
  taskTypeId ? `${spec.kind}:${taskTypeId}` : spec.kind;

/** What the editor changes: each list's layout and each detail's (null: drawn
 *  as shipped), by {@link detailKey}, and the list the target opens on. Save
 *  stores only what changed, each on its own. */
type Draft = {
  lists: Partial<Record<ListLayoutReadKind, ListLayoutDefinition | null>>;
  details: Partial<Record<string, DetailLayoutDefinitionInput | null>>;
  opensOn: ListLayoutReadKind;
};

const draftOf = (set: LayoutSet, details: EditableDetail<PropertyDefinition>[]): Draft => {
  const lists = listLayouts(set);
  return {
    lists: Object.fromEntries(
      lists.map((layout) => [layout.kind, layout.updated_at ? layout.definition : null])
    ),
    details: Object.fromEntries(
      details.map((detail) => [
        detailKey(detail),
        detailLayoutOf(set, detail.spec.kind, detail.taskTypeId),
      ])
    ),
    opensOn: lists.find((layout) => layout.is_default)?.kind ?? "board",
  };
};

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** What a save sends to make `base` into `draft`: each layout that changed,
 *  saved or put back as shipped, then the list it opens on, if that moved. */
const changesFrom = (
  base: Draft,
  draft: Draft,
  details: EditableDetail<PropertyDefinition>[]
): LayoutChange<string, StoredPreset>[] => {
  const changes: LayoutChange<string, StoredPreset>[] = [];
  for (const [kind, definition] of Object.entries(draft.lists) as [
    ListLayoutReadKind,
    ListLayoutDefinition | null,
  ][]) {
    if (same(definition, base.lists[kind])) continue;
    changes.push(definition ? { save: { kind, definition } } : { reset: kind });
  }
  for (const detail of details) {
    const key = detailKey(detail);
    const definition = draft.details[key] ?? null;
    if (same(definition, base.details[key] ?? null)) continue;
    const { kind } = detail.spec;
    const taskTypeId = detail.taskTypeId;
    changes.push(
      definition
        ? { save: { kind, ...(taskTypeId ? { task_type_id: taskTypeId } : {}), definition } }
        : { reset: kind, ...(taskTypeId ? { taskTypeId } : {}) }
    );
  }
  if (draft.opensOn !== base.opensOn) changes.push({ opensOn: draft.opensOn });
  return changes;
};

/** Where a part is put when it is added: into the group (or region) that is
 *  selected, after the part that is, or at the end of `fallback`. */
const placeFor = (
  tree: LayoutNode,
  selection: Selection,
  fallback: NodePath
): { parent: NodePath; index: number } => {
  const end = { parent: fallback, index: nodeAt(tree, fallback)?.children?.length ?? 0 };
  if (selection.kind !== "part") return end;
  const node = nodeAt(tree, selection.path);
  if (!node || selection.path.length === 0) return end;
  if (HOLDERS.has(node.type)) {
    return { parent: selection.path, index: node.children?.length ?? 0 };
  }
  return { parent: selection.path.slice(0, -1), index: (selection.path.at(-1) ?? 0) + 1 };
};

/** Whether a selection still names something in what is open, as an undo may
 *  take away what was selected. */
const stillThere = (selection: Selection, tree: LayoutNode, columns: string[]): boolean => {
  if (selection.kind === "part") return nodeAt(tree, selection.path) !== undefined;
  if (selection.kind === "column") return columns.includes(selection.field);
  return true;
};

/**
 * A target's layouts, edited where they are seen: a project's table, board and
 * calendar and its task's detail, or the initiative calendar's event detail.
 * It takes the whole screen: which layout is open and what can be done across
 * the top, the outline of it on the left, it drawn with the target's own in
 * the middle, and the settings of what is selected on the right.
 *
 * Every change is a draft until Save, which stores each layout that changed on
 * its own, so the others keep their dates; readers see the saved layouts until
 * then. Nothing changes while a save is under way, and leaving with changes,
 * or during a save, asks first.
 */
export const LayoutEditor = <D extends PropertyDefinition>({
  t,
  initiativeId,
  lists,
  details,
  presets,
  plugins = NO_PLUGINS,
  propertyEnv,
  layouts,
  save,
  initialKind,
  properties,
  propertiesHref,
  onClose,
}: {
  /** Reads the words of what is laid out: its kinds' fields, parts and lists,
   *  and what the editor says of them. */
  t: LayoutEnv["t"];
  /** The initiative a field made in the editor is made in; none for a
   *  plug-in's own. */
  initiativeId?: number;
  /** Its lists, drawn with its items. A target without offers its lists'
   *  presets alone. */
  lists?: EditableLists<D>;
  details: EditableDetail<D>[];
  /** The presets its lists offer; a target with no lists has none. */
  presets?: EditablePresets;
  /** The plug-ins that draw on its items. */
  plugins?: LayoutPlugins;
  /** The initiative's properties, which its fields may show, and how a new
   *  one is made. */
  propertyEnv: Pick<PropertyEnv<D>, "definitions"> &
    Partial<Pick<PropertyEnv<D>, "createProperty">>;
  /** The target's layouts, read by someone who may change them. */
  layouts: LayoutSet;
  /** Stores `changes`, in order, answering with the layouts as stored. One
   *  that fails says why itself. */
  save: SaveLayouts;
  /** The layout to open on: a list's kind, or the task's detail. */
  initialKind?: string;
  /** The target's own properties (a project's, a collection's), listed beside
   *  its layouts, each said where it is placed by `placement`. */
  properties?: (placement: (definition: PropertyDefinition) => string) => ReactNode;
  /** Where the initiative's tags are set up: what a field showing one links
   *  to. */
  propertiesHref: string;
  onClose: () => void;
}) => {
  const wide = atLeast(useWidthClass(), "md");
  const [base, setBase] = useState(() => draftOf(layouts, details));
  const [history, dispatch] = useReducer(historyReducer<Draft>, base, startHistory<Draft>);
  const draft = history.present;
  const kinds = listLayouts(layouts).map((layout) => layout.kind);
  const listName = (kind: ListLayoutReadKind) => t(listLayoutLooks[kind].labelKey);
  const offered = [...kinds, ...details.map(detailKey)];
  const [active, setActive] = useState<string>(
    initialKind && offered.includes(initialKind as ListLayoutReadKind)
      ? initialKind
      : lists
        ? draft.opensOn
        : details[0]
          ? detailKey(details[0])
          : ""
  );
  const [selected, setSelected] = useState<Selection>(LAYOUT_SELECTED);
  const openDetail = details.find((detail) => detailKey(detail) === active);
  const onDetail = openDetail !== undefined;
  const shapeOf = (kind: ListLayoutReadKind): ListShape => {
    const shape = lists?.shape ?? NO_SHAPE;
    return typeof shape === "function" ? shape(kind) : shape;
  };
  const current: ListLayout | null = onDetail
    ? null
    : {
        kind: active as ListLayoutReadKind,
        definition: draft.lists[active as ListLayoutReadKind] ?? {},
        shape: shapeOf(active as ListLayoutReadKind),
      };
  const stored = openDetail ? (draft.details[detailKey(openDetail)] ?? null) : null;
  const detail = useMemo(
    () =>
      openDetail ? openDetail.spec.root(stored as StoredRegions | null, plugins.shipped) : null,
    [openDetail, stored, plugins]
  );
  const [width, setWidth] = useState<PreviewWidth>("desktop");
  const dirty = !same(draft, base);
  const [saving, setSaving] = useState(false);

  // Someone else's change, read while nothing is changed here, is what the
  // editor starts from. One read mid-edit is set aside: Save sends only what
  // this editor changed, against what it started from.
  const adopt = (stored: LayoutSet) => {
    const fresh = draftOf(stored, details);
    setSeen(stored);
    setBase(fresh);
    dispatch({ type: "reset", present: fresh });
  };
  const [seen, setSeen] = useState(layouts);
  if (seen !== layouts && !saving) {
    setSeen(layouts);
    if (!dirty) adopt(layouts);
  }

  // The owner whose properties its fields may be: a project's tasks', or a
  // collection's files'.
  const owner = lists?.owner;
  const definitions = propertyEnv.definitions.data ?? NO_DEFINITIONS;
  // A detail's fields are its own; a list's are its target's.
  const fields = useMemo(
    () => (openDetail ?? lists)?.fields(definitions, plugins.fields) ?? NO_FIELDS,
    [lists, openDetail, definitions, plugins]
  );
  // The tree the part edits change.
  const tree = current ? cardOf(current.definition, fields, current.shape) : (detail ?? EMPTY_TREE);
  const columns = current ? columnsOf(current.definition, fields, current.shape) : [];
  const selection = stillThere(selected, tree, columns) ? selected : LAYOUT_SELECTED;

  // Which lists the target's menu offers, as the draft has them: each its own
  // layout does not hide. A project shows one at least.
  const hiddenOf = (kind: ListLayoutReadKind, lists: Draft["lists"] = draft.lists) =>
    lists[kind]?.hidden ?? false;
  const shownKinds = kinds.filter((kind) => !hiddenOf(kind));
  /** `lists`, with the list it opens on moved to the first shown where the one
   *  it was on is not. */
  const withLists = (lists: Draft["lists"]): Draft => {
    const shown = kinds.filter((kind) => !hiddenOf(kind, lists));
    const opensOn = shown.includes(draft.opensOn) ? draft.opensOn : (shown[0] ?? draft.opensOn);
    return { ...draft, lists, opensOn };
  };

  /** The names of the layouts that show the property, as the draft has
   *  them: each shown list, and each page, that places it or shows every
   *  property. */
  const shownOn = (propertyId: number): string[] => {
    const field = propertyFieldId(propertyId);
    const onLists = shownKinds.filter((kind) => {
      const definition = draft.lists[kind] ?? {};
      if (kind === "table") return columnsOf(definition, NO_FIELDS, shapeOf(kind)).includes(field);
      if (!CARD_LISTS.has(kind)) return false;
      const card = cardOf(definition, NO_FIELDS, shapeOf(kind));
      return namedFields(card).has(field) || holdsPart(card, "properties");
    });
    const onPages = details.filter((each) => {
      const page = each.spec.root(draft.details[detailKey(each)] as StoredRegions | null);
      return placedProperties(page).has(propertyId) || holdsPart(page, "properties");
    });
    return [
      ...onLists.map(listName),
      ...onPages.map((each) => t(each.words.name, { name: each.typeName })),
    ];
  };
  // The target's own properties, managed beside the layout they are placed on.
  const propertiesPanel =
    properties && selection.kind === "layout" ? (
      <LayoutProperties list={properties} shownOn={shownOn} />
    ) : null;

  const changeDraft = (next: Draft, then?: Selection) => {
    if (saving) return;
    dispatch({ type: "change", present: next });
    if (then) setSelected(then);
  };
  const changeList = (definition: ListLayoutDefinition, then?: Selection) => {
    if (current) {
      changeDraft({ ...draft, lists: { ...draft.lists, [current.kind]: definition } }, then);
    }
  };
  const changeDetail = (layout: DetailLayoutDefinitionInput | null, then?: Selection) => {
    if (openDetail) {
      changeDraft(
        { ...draft, details: { ...draft.details, [detailKey(openDetail)]: layout } },
        then
      );
    }
  };
  /** The open tree, changed: a board's card, or the detail, which is then the
   *  target's own. */
  const changeTree = (next: LayoutNode, then?: Selection) => {
    if (current) changeList(withCard(current.definition, next), then);
    else changeDetail(storedLayout(next), then);
  };

  const edits: LayoutEdits = {
    select: setSelected,
    makeDefault: () => {
      if (current) changeDraft({ ...draft, opensOn: current.kind });
    },
    showList: (shown) => {
      if (!current) return;
      changeDraft(
        withLists({ ...draft.lists, [current.kind]: { ...current.definition, hidden: !shown } })
      );
    },
    movePart: (from, to) => {
      changeTree(
        moveNode(tree, from, to),
        selection.kind === "part"
          ? { kind: "part", path: pathAfterMove(selection.path, from, to) }
          : selection
      );
    },
    removePart: (path) => {
      const after = selection.kind === "part" ? pathAfterRemove(selection.path, path) : null;
      changeTree(
        changeAt(tree, path, () => null),
        { kind: "part", path: after ?? path.slice(0, -1) }
      );
    },
    changePart: (path, node) => changeTree(changeAt(tree, path, () => node)),
    addPart: (node, at) => {
      // A detail takes what is added into its main column; a card at its end.
      const { parent, index } = at ?? placeFor(tree, selection, onDetail ? [1] : []);
      // What was added is selected, to change it at once.
      changeTree(insertAt(tree, parent, node, index), {
        kind: "part",
        path: [...parent, index],
      });
    },
    resetLayout: () =>
      current
        ? changeDraft(withLists({ ...draft.lists, [current.kind]: null }), LAYOUT_SELECTED)
        : changeDetail(null, LAYOUT_SELECTED),
    moveColumn: (from, to) => {
      if (!current) return;
      const next = [...columns];
      const [moved] = next.splice(from, 1);
      next.splice(to, 0, moved);
      changeList({ ...current.definition, columns: next });
    },
    removeColumn: (field) => {
      if (!current) return;
      changeList(
        { ...current.definition, columns: columns.filter((each) => each !== field) },
        LAYOUT_SELECTED
      );
    },
    addColumn: (field, index) => {
      if (!current) return;
      const next = [...columns];
      next.splice(index ?? next.length, 0, field);
      changeList({ ...current.definition, columns: next }, { kind: "column", field });
    },
    changeDisplay: (field, display) => {
      if (!current) return;
      changeList({
        ...current.definition,
        displays: { ...current.definition.displays, [field]: display },
      });
    },
    changePresets: (presets) => {
      if (current) changeList({ ...current.definition, presets });
    },
    changeGroupings: (groupings, groupBy) => {
      if (current) changeList({ ...current.definition, groupings, group_by: groupBy });
    },
    changeLimits: (limits) => {
      if (current) changeList({ ...current.definition, limits });
    },
  };

  // What Add offers, in the outline and at a point on the canvas, and what a
  // pick does there.
  // The part showing every value shows the tags holding one, and the
  // target's own properties where it has them.
  const propertiesPart =
    owner || openDetail?.properties ? "layouts:allPropertiesAndTagValues" : "layouts:allTagValues";
  const labels = partLabels(
    t,
    fields,
    plugins.installs,
    propertiesPart,
    openDetail?.words.parts,
    openDetail?.forms
  );
  const { labelOf, partLabel } = labels;
  const listed = current
    ? listChoices(current, fields, plugins, t, propertiesPart)
    : detail && openDetail
      ? detailChoices(detail, openDetail, fields, plugins, t, propertiesPart)
      : { fields: [], plugins: [], parts: [] };
  // Wherever a field can be placed, a new one can be made, placed where Add
  // was opened: the owner's properties, or a tag of the initiative's holding a
  // value. What holds no properties (a tool plug-in's rows) makes none.
  const create = propertyEnv.createProperty;
  const choices =
    !create || current?.kind === "calendar" || current?.kind === "gantt" || (!current && !detail)
      ? listed
      : { ...listed, newField: { initiativeId, owner, create } };
  const addersAt = (place?: Place): Adders =>
    current?.kind === "table"
      ? { onField: (id) => edits.addColumn(id, place?.index), onPart: noop, onNode: noop }
      : {
          onField: (id) => edits.addPart({ type: "field", props: { field: id } }, place),
          onPart: (plugin, part) =>
            edits.addPart({ type: "plugin", props: { plugin, part } }, place),
          onNode: (node) => edits.addPart(node, place),
        };
  // The regions of a detail, and a card itself, stay where they are.
  const fixedDepth = onDetail ? 1 : 0;
  const holds = (of: Selection) =>
    of.kind === "part" && HOLDERS.has(nodeAt(tree, of.path)?.type ?? "");
  const tools: CanvasTools = {
    locked: saving,
    revision: draft,
    knows: (of) =>
      of.kind === "column"
        ? columns.includes(of.field)
        : of.kind === "part" &&
          nodeAt(tree, of.path) !== undefined &&
          // The detail itself is the outline's top row, not a part.
          !(onDetail && of.path.length === 0),
    inside: (of) => {
      const node = of.kind === "part" ? nodeAt(tree, of.path) : undefined;
      return of.kind === "part" && node && HOLDERS.has(node.type) && !node.children?.length
        ? { parent: of.path, index: 0 }
        : null;
    },
    nameOf: (of) => {
      if (of.kind === "column") {
        const field = fields.get(of.field);
        return field ? labelOf(field) : "";
      }
      const node = of.kind === "part" ? nodeAt(tree, of.path) : undefined;
      return node ? partLabel(node) : "";
    },
    around: (of) => {
      if (of.kind === "column") {
        const index = columns.indexOf(of.field);
        return index < 0
          ? null
          : {
              before: { parent: [], index },
              after: { parent: [], index: index + 1 },
              across: true,
            };
      }
      if (of.kind !== "part" || of.path.length <= fixedDepth) return null;
      const parent = of.path.slice(0, -1);
      const index = of.path.at(-1) ?? 0;
      const holder = nodeAt(tree, parent);
      return {
        before: { parent, index },
        after: { parent, index: index + 1 },
        across: holder?.type === "stack" && holder.props?.direction === "row",
      };
    },
    holds,
    movable: (of) => of.kind === "column" || (of.kind === "part" && of.path.length > fixedDepth),
    move: (from, over, after) => {
      if (from.kind === "column" && over.kind === "column") {
        const at = columns.indexOf(from.field);
        let to = columns.indexOf(over.field) + (after ? 1 : 0);
        if (at < to) to -= 1;
        if (at >= 0 && to !== at) edits.moveColumn(at, to);
        return;
      }
      if (from.kind !== "part" || over.kind !== "part") return;
      // Onto a group, it goes last in it; beside a part, before or after it.
      const to = holds(over)
        ? dropInto(tree, from.path, over.path)
        : over.path.length > 0
          ? dropAt(from.path, over.path.slice(0, -1), (over.path.at(-1) ?? 0) + (after ? 1 : 0))
          : null;
      if (to && pathKey(to) !== pathKey(from.path)) edits.movePart(from.path, to);
    },
    addAt: (place, trigger, onOpenChange) => (
      <AddPicker
        choices={choices}
        labelOf={labelOf}
        adders={addersAt(place)}
        locked={saving}
        trigger={trigger}
        onOpenChange={onOpenChange}
      />
    ),
  };

  // Leaving on purpose (Close after the question) passes.
  const leaving = useRef(false);

  const commit = async () => {
    setSaving(true);
    try {
      const stored = await save(changesFrom(base, draft, details));
      // Left while it saved, the editor has nothing more to say of it.
      if (leaving.current) return;
      if (stored) adopt(stored);
      host.toast.success(t("layouts:saved"));
    } catch {
      // The draft stays, to save again.
    } finally {
      setSaving(false);
    }
  };
  const blocker = host.useBlocker(() => (dirty || saving) && !leaving.current);
  const [asking, setAsking] = useState(false);
  const close = () => {
    if (dirty || saving) setAsking(true);
    else onClose();
  };

  // The keys people already reach for: undo and redo, wherever focus is but
  // a text field, which keeps its own, and never while a save is under way.
  const savingRef = useRef(saving);
  savingRef.current = saving;
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target?.closest("input, textarea, [contenteditable='true']")) return;
      if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== "z") return;
      event.preventDefault();
      if (!savingRef.current) dispatch({ type: event.shiftKey ? "redo" : "undo" });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <div
      className="fixed inset-x-0 top-app bottom-0 z-50 flex flex-col bg-background"
      role="dialog"
      aria-modal="true"
      aria-label={t("layouts:title")}
    >
      <header className="flex h-14 shrink-0 items-center gap-2 border-b px-3">
        <Button
          type="button"
          variant="ghost"
          size="icon"
          aria-label={t("layouts:close")}
          onClick={close}
        >
          <X className="h-4 w-4" />
        </Button>
        <Select
          value={active}
          disabled={!wide}
          onValueChange={(value) => {
            setActive(value);
            setSelected(LAYOUT_SELECTED);
          }}
        >
          <SelectTrigger className="w-56" aria-label={t("layouts:layout")}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {kinds.map((kind) => (
              <SelectItem key={kind} value={kind}>
                {hiddenOf(kind)
                  ? t("layouts:hiddenList", { name: listName(kind) })
                  : listName(kind)}
              </SelectItem>
            ))}
            {kinds.length > 0 ? <SelectSeparator /> : null}
            {details.map((detail) => (
              <SelectItem key={detailKey(detail)} value={detailKey(detail)}>
                {t(detail.words.name, { name: detail.typeName })}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <div className="flex-1" />
        <ToggleGroup
          type="single"
          value={width}
          onValueChange={(next) => next && setWidth(next as PreviewWidth)}
          aria-label={t("layouts:previewWidth")}
          disabled={!wide}
        >
          {WIDTHS.map(({ width: each, icon: Icon }) => (
            <ToggleGroupItem
              key={each}
              value={each}
              aria-label={t(`layouts:width.${each}`)}
              className="h-8 w-8"
            >
              <Icon className="h-4 w-4" />
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          aria-label={t("layouts:undo")}
          disabled={saving || history.past.length === 0}
          onClick={() => dispatch({ type: "undo" })}
        >
          <Undo2 className="h-4 w-4" />
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          aria-label={t("layouts:redo")}
          disabled={saving || history.future.length === 0}
          onClick={() => dispatch({ type: "redo" })}
        >
          <Redo2 className="h-4 w-4" />
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={!dirty || saving}
          onClick={() => {
            dispatch({ type: "reset", present: base });
            setSelected(LAYOUT_SELECTED);
          }}
        >
          {t("layouts:discard")}
        </Button>
        <Button type="button" size="sm" disabled={!dirty || saving} onClick={() => void commit()}>
          {saving ? t("layouts:saving") : t("ui:save")}
        </Button>
      </header>
      {/* A screen too narrow to edit on keeps the draft, and says so. */}
      {!wide ? (
        <p className="p-6 text-muted-foreground text-sm">{t("layouts:compact")}</p>
      ) : current && lists ? (
        <div className="grid min-h-0 flex-1 grid-cols-[16rem_minmax(0,1fr)_18rem]">
          <aside className="min-h-0 border-r">
            <ListLayoutOutline
              name={listName(current.kind)}
              layout={current}
              fields={fields}
              labels={labels}
              choices={choices}
              adders={addersAt()}
              selection={selection}
              edits={edits}
              locked={saving}
            />
          </aside>
          <main className="min-h-0">
            {lists.preview({
              layout: current,
              fields,
              frame: (list, bar) => (
                <CanvasFrame
                  width={width}
                  selection={selection}
                  onSelect={setSelected}
                  tools={tools}
                  bar={bar}
                >
                  {list}
                </CanvasFrame>
              ),
              edits,
              locked: saving,
            })}
          </main>
          <aside className="min-h-0 overflow-y-auto border-l">
            <ListLayoutSettings
              t={t}
              name={listName(current.kind)}
              layout={current}
              presets={presets}
              help={lists.help(current.kind)}
              opensFirst={draft.opensOn === current.kind}
              shown={{
                value: !hiddenOf(current.kind),
                canHide: shownKinds.some((kind) => kind !== current.kind),
              }}
              stored={draft.lists[current.kind] != null}
              fields={fields}
              settings={lists.settings?.(current, fields, edits)}
              selection={selection}
              edits={edits}
              locked={saving}
              propertiesHref={propertiesHref}
            />
            {propertiesPanel}
          </aside>
        </div>
      ) : current && presets ? (
        // A list with nothing of its own to draw here (the calendar's events
        // and tasks): its settings, which are its presets.
        <div className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto w-full max-w-xl">
            <ListLayoutSettings
              t={t}
              name={listName(current.kind)}
              layout={current}
              presets={presets}
              help="layouts:calendarListHelp"
              stored={draft.lists[current.kind] != null}
              fields={fields}
              selection={LAYOUT_SELECTED}
              edits={edits}
              locked={saving}
              propertiesHref={propertiesHref}
            />
          </div>
        </div>
      ) : detail && openDetail ? (
        <div className="grid min-h-0 flex-1 grid-cols-[16rem_minmax(0,1fr)_18rem]">
          <aside className="min-h-0 border-r">
            <DetailLayoutOutline
              t={t}
              detail={detail}
              of={openDetail}
              fields={fields}
              labels={labels}
              choices={choices}
              adders={addersAt()}
              selection={selection}
              edits={edits}
              locked={saving}
            />
          </aside>
          <main className="min-h-0">
            <CanvasFrame width={width} selection={selection} onSelect={setSelected} tools={tools}>
              {openDetail.preview(detail)}
            </CanvasFrame>
          </main>
          <aside className="min-h-0 overflow-y-auto border-l">
            <DetailLayoutSettings
              t={t}
              detail={detail}
              of={openDetail}
              stored={stored !== null}
              fields={fields}
              selection={selection}
              edits={edits}
              locked={saving}
              propertiesHref={propertiesHref}
            />
            {propertiesPanel}
          </aside>
        </div>
      ) : null}
      <ConfirmDialog
        open={asking || blocker.blocked}
        onOpenChange={(open) => {
          if (open) return;
          setAsking(false);
          blocker.reset();
        }}
        title={t("layouts:unsavedTitle")}
        description={t(saving ? "layouts:savingBody" : "layouts:unsavedBody")}
        confirmLabel={t("layouts:leave")}
        cancelLabel={t("layouts:stay")}
        onConfirm={() => {
          leaving.current = true;
          setAsking(false);
          if (blocker.blocked) blocker.proceed();
          else onClose();
        }}
        destructive
      />
    </div>
  );
};
