/**
 * What Initiative adds to each of its kinds' details: the plug-ins installed
 * in an item's initiative, whose fields and parts are drawn on it, its links,
 * and the community it lives in.
 */

import { createContext, Fragment, useContext, useMemo, useRef } from "react";
import { useTranslation } from "react-i18next";

import type { DetailLayoutReadKind, EndpointRef } from "@/api/generated/initiativeAPI.schemas";
import { EntityLinkField } from "@/components/entities/EntityLinkField";
import type { RelationsLayout } from "@/components/entities/RelationsSection";
import { ToolRelationsPanel } from "@/components/entities/ToolRelationsPanel";
import type { ColumnLabel } from "@/components/tools/history/VersionChanges";
import { VersionHistoryButton } from "@/components/tools/history/VersionHistory";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { type FieldSaveKind, useItemFieldSave } from "@/hooks/useFieldSave";
import { useProjectLayoutEnv } from "@/hooks/useLayoutEnv";
import { usePropertyEnv } from "@/hooks/usePropertyEnv";
import type { LinkedRef } from "@/lib/relationships";
import type { ToolRelationEntity } from "@/lib/tools";
import {
  type DetailExtension,
  type DetailItem,
  type DetailKind,
  type ItemHome,
  useItemHome,
} from "@/ui/layouts/DetailLayoutView";
import { ItemDraftContext } from "@/ui/layouts/editing";

import {
  FieldsInParts,
  fieldsInParts,
  PluginFieldOnDetail,
  pluginFields,
  pluginKindOf,
  pluginParts,
  shippedPluginParts,
  usePluginsOnItems,
} from "./plugins";

/** What an item's links are kept under: the tool entity, and the item itself
 *  where it is not that entity. */
export interface ItemLinks {
  entity: ToolRelationEntity;
  target?: EndpointRef;
  title?: string;
  layout?: RelationsLayout;
}

/** What an item's history is kept as, and how a version of it goes back:
 *  through the field save its detail saves it with. */
export interface ItemHistory<I = unknown, P = unknown> {
  /** The kind it is kept as. */
  kind: string;
  saves: FieldSaveKind<I, P>;
  /** What its own columns are called, where its kind names them itself. */
  label?: ColumnLabel;
  /** Its update from its own columns as they were, where it does not take
   *  them by their names. */
  patch?: (columns: Record<string, unknown>) => P;
}

/** Where one of Initiative's items lives: in an initiative, or none for a
 *  community's own tool, opened in one of its tools, its links kept, and
 *  the history it keeps where its detail is where it is edited. */
type InitiativeHome<I = unknown, P = unknown> = {
  initiativeId: number | null;
  canOpen: { tool: string; id: number };
  links: ItemLinks;
  history?: ItemHistory<I, P>;
};

/** One of Initiative's kinds of item, whose home also says where an item's
 *  links are kept. */
export type InitiativeDetail<I extends DetailItem, C, P> = DetailKind<
  I,
  C,
  P,
  InitiativeHome<I, P>
>;

const useLinkedHome = useItemHome<InitiativeHome>;

/** The links an item being added is to be made with. */
export const AddingLinks = createContext<{
  value: LinkedRef[];
  onChange: (next: LinkedRef[]) => void;
} | null>(null);

const ItemRelations = () => {
  const home = useLinkedHome();
  return (
    <ToolRelationsPanel
      tool={home.canOpen.tool}
      entity={home.links.entity}
      target={home.links.target}
      canEdit={!home.readOnly}
      entityTitle={home.links.title}
      defaultLayout={home.links.layout}
    />
  );
};

/** An item's version history, a version of it saved back through its
 *  kind's own field save. */
const ItemVersionHistory = <I extends DetailItem, P>({
  item,
  history,
}: {
  item: I;
  history: ItemHistory<I, P>;
}) => {
  const { t } = useTranslation("history");
  const home = useLinkedHome();
  const refused = useRef<unknown>(null);
  const fields = useItemFieldSave(history.saves, item.id, t("restore.parts.fields"), {
    onFailed: (error) => {
      refused.current = error;
    },
  });
  return (
    <VersionHistoryButton
      canEdit
      kind={history.kind}
      item={item}
      initiativeId={home.initiativeId}
      owner={home.owner}
      label={history.label}
      save={async (columns) => {
        refused.current = null;
        // An update takes the item's own columns by their names, unless its
        // kind says how it takes them.
        const patch = history.patch ? history.patch(columns) : (columns as P);
        if (!(await fields.save({ patch, shows: {} }))) return Promise.reject(refused.current);
      }}
    />
  );
};

/** What an item being added is to be linked to, written once it is made. */
const LinksToMake = () => {
  const { t } = useTranslation("relations");
  const home = useLinkedHome();
  const links = useContext(AddingLinks);
  if (!links || home.initiativeId === null) return null;
  return (
    <EntityLinkField
      label={t("groups.attached.title")}
      initiativeId={home.initiativeId}
      value={links.value}
      onChange={links.onChange}
    />
  );
};

const RELATIONS = { relations: () => <ItemRelations /> };
const LINKS_TO_MAKE = { relations: () => <LinksToMake /> };

// Nothing on a detail opens a task through its fields' links.
const NO_TASK = () => "";

/**
 * Initiative's extension of an item's detail, which each of its kinds draws
 * with. One being added draws what needs nothing saved: the links to make,
 * and nothing a plug-in draws.
 */
export const useInitiativeExtension = <I extends DetailItem, P = unknown>(
  home: Pick<
    ItemHome<unknown, unknown> & InitiativeHome<I, P>,
    "initiativeId" | "owner" | "readOnly" | "history"
  >,
  kind: DetailLayoutReadKind
): DetailExtension<I> => {
  const { i18n } = useTranslation();
  const communityId = useActiveCommunityId();
  const { history } = home;
  const projectEnv = useProjectLayoutEnv(NO_TASK);
  // What the detail's property fields read and write, for a reader who may
  // change the item.
  const properties = usePropertyEnv({
    initiativeId: home.initiativeId,
    owner: home.owner,
    enabled: !home.readOnly,
  });
  const env = useMemo(() => ({ ...projectEnv, properties }), [projectEnv, properties]);
  const plugins = usePluginsOnItems(home.initiativeId, true, pluginKindOf(kind));
  const adding = useContext(ItemDraftContext) !== null;
  const fields = useMemo(() => pluginFields(plugins, i18n.language), [plugins, i18n.language]);
  const more = useMemo(() => shippedPluginParts(plugins), [plugins]);
  const parts = useMemo(
    () => (adding ? LINKS_TO_MAKE : { ...pluginParts(plugins), ...RELATIONS }),
    [adding, plugins]
  );
  return {
    env,
    fields,
    more,
    parts,
    // A plug-in's field, whose value is the plug-in's to change.
    field: (field, item) =>
      field.plugin ? <PluginFieldOnDetail plugins={plugins} field={field} item={item} /> : null,
    // Its history is read by whoever can change it.
    actions:
      history && !home.readOnly
        ? (item) => <ItemVersionHistory item={item} history={history} />
        : undefined,
    wrap: (tree, children) => (
      // An item of another community is another item, though its id is the
      // same: it starts afresh, with none of this one's drafts.
      <Fragment key={communityId}>
        <FieldsInParts.Provider value={fieldsInParts(tree, plugins)}>
          {children}
        </FieldsInParts.Provider>
      </Fragment>
    ),
  };
};
