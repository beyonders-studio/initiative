import { useExtensionSignalValue } from "@lexical/react/useExtensionSignalValue";
import { PanelTop, RectangleEllipsis } from "lucide-react";
import { type ReactNode, useRef } from "react";
import { useTranslation } from "react-i18next";
import type * as Y from "yjs";

import { writeWithAi } from "@/api/generated/ai/ai";
import { FileType } from "@/api/generated/initiativeAPI.schemas";
import {
  EditorInitiativeContext,
  EditorSubjectContext,
} from "@/components/editor/context/editor-initiative-context";
import { DocumentSuggestions } from "@/components/editor/DocumentSuggestions";
import { InitiativeExtension } from "@/components/editor/initiative-extension";
import { AIWritingMenu, AIWritingPlugin } from "@/components/editor/plugins/ai-writing-plugin";
import { EntityMentionsPlugin } from "@/components/editor/plugins/entity-mentions-plugin";
import { LazyEmbedDialog } from "@/components/editor/plugins/lazy-embed-dialog";
import { MentionsPlugin } from "@/components/editor/plugins/mentions-plugin";
import { ContinueWritingPickerPlugin } from "@/components/editor/plugins/picker/continue-writing-picker-plugin";
import {
  EmbedPickerPlugin,
  SmartChipPickerPlugins,
} from "@/components/editor/plugins/picker/smart-chip-picker-plugin";
import { SmartChipInsertDialog } from "@/components/editor/plugins/smart-chip-insert-dialog";
import { SMART_CHIP_MENU } from "@/components/editor/plugins/smart-chip-menu";
import {
  WidgetPickerPlugin,
  WidgetPlugin,
  widgetInsertAction,
} from "@/components/editor/plugins/widget-plugin";
import { WikilinksPlugin } from "@/components/editor/plugins/wikilinks-plugin";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useAIEnabled } from "@/hooks/useAIEnabled";
import { useSelfInCommunity } from "@/hooks/useCommunities";
import { SMART_CHIP_KINDS } from "@/lib/smartChips";
import { getUserDisplayName } from "@/lib/userDisplay";
import type { CollaborationProvider } from "@/lib/yjs/CollaborationProvider";
import { Editor as CoreEditor, type EditorProps as CoreEditorProps } from "@/ui/editor/editor";
import type { InsertAction } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { SuggestionsExtension } from "@/ui/editor/suggestions/suggestions-extension";
import type { EditorSuggestions } from "@/ui/editor/suggestions/suggestions-plugin";
import { getUserColorHsl } from "@/ui/lib/userColor";

export interface EditorProps
  extends Omit<
    CoreEditorProps,
    | "collaboration"
    | "extension"
    | "plugins"
    | "pickerOptions"
    | "insertActions"
    | "selectionActions"
    | "readImport"
    | "suggestions"
    | "aside"
  > {
  collaborative?: boolean;
  providerFactory?: ((id: string, yjsDocMap: Map<string, Y.Doc>) => CollaborationProvider) | null;
  /** Whether this body has synced with its room at least once — see
   *  `EditorCollaboration.hasSynced`. */
  hasSynced?: boolean;
  initiativeId?: number | null;
  /** What is being written, as a reference (`file:12`). Neither trigger
   *  offers it: a page does not point at itself, and a link to it would open
   *  the page the words are already on. Absent while it does not exist yet,
   *  which is a thing nothing can point at anyway. */
  subject?: string | null;
  /** Whether this is a standard document — prose with a caret. `#` is offered
   *  only here: a whiteboard and a spreadsheet are not written into, and a file
   *  or a linked page has no body of its own to write in. */
  supportsEntityMentions?: boolean;
  onWikilinkNavigate?: (fileId: number) => void;
  /** The document this body is, where its editors may suggest in it: its
   *  margin then holds the suggestions and what is said about them. With it,
   *  the mode the page has it in, and what hears each switch. */
  suggestable?:
    | ({ subjectType: string; subjectId: number } & Pick<
        EditorSuggestions,
        "mode" | "onModeChange"
      >)
    | null;
}

/**
 * The editor state in a file Initiative exported: the `initiative-file`
 * envelope (discriminated by `type`, or `kind`, the field's name in early
 * exports), and the same envelope under its earlier `initiative-document` name.
 */
const readExport = (file: Record<string, unknown>): unknown => {
  const isEnvelope = (name: string): boolean => file.type === name || file.kind === name;
  const lexical =
    (isEnvelope("initiative-file") && file.file_type === FileType.lexical) ||
    (isEnvelope("initiative-document") && file.document_type === "native");
  return lexical ? file.content : null;
};

/** The host's typeaheads and writing help, which put things other than words
 *  into the document: none of it is there while suggesting, which carries
 *  words alone. */
function HostPlugins({ children }: { children: ReactNode }) {
  const suggesting = useExtensionSignalValue(SuggestionsExtension, "mode") === "suggesting";
  return suggesting ? null : children;
}

/**
 * Initiative's document editor: the core with Initiative's extension, and
 * what goes with it on the page — references, chips and embeds from the
 * page's initiative, @-mentions, writing help and live collaboration.
 */
export function Editor({
  readOnly = false,
  collaborative = false,
  providerFactory,
  hasSynced = true,
  initiativeId = null,
  subject,
  supportsEntityMentions = false,
  onWikilinkNavigate,
  suggestable = null,
  ...props
}: EditorProps) {
  const { t } = useTranslation("editor");
  const user = useSelfInCommunity();
  const cursorColor = useRef(user ? getUserColorHsl(user.id) : "hsl(0, 0%, 70%)");
  const communityId = useActiveCommunityId();
  const { isEnabled: aiEnabled } = useAIEnabled(initiativeId);
  // Writing help is for writing: offered where AI is on and the body is editable.
  const aiWriting = aiEnabled && !readOnly && communityId > 0;

  const insertActions: InsertAction[] = supportsEntityMentions
    ? [
        {
          id: "smart-chip",
          label: t("smartChips.insert"),
          icon: <RectangleEllipsis className="size-4" />,
          run: () => undefined,
          choices: SMART_CHIP_KINDS.map((kind) => {
            const { icon, labelKey } = SMART_CHIP_MENU[kind];
            const label = t(labelKey as never) as string;
            return {
              id: kind,
              label,
              icon,
              run: (editor, showModal) =>
                showModal(label, (onClose) => (
                  <SmartChipInsertDialog
                    chipKind={kind}
                    initiativeId={initiativeId}
                    activeEditor={editor}
                    onClose={onClose}
                  />
                )),
            };
          }),
        },
        // A thing shown in full, or the tasks a filter matches — what `![[ ]]`
        // and the `/` menu's Embed make, for whoever reaches for the toolbar.
        {
          id: "reference-embed",
          label: t("embeds.insert"),
          icon: <PanelTop className="size-4" />,
          run: (editor, showModal) =>
            showModal(t("embeds.insert"), (onClose) => (
              <LazyEmbedDialog activeEditor={editor} onClose={onClose} />
            )),
        },
        // A dashboard widget, set up with the dashboard's own picker and
        // settings.
        widgetInsertAction(t),
      ]
    : [];

  return (
    // Outside the composer on purpose: embeds render as Lexical decorators,
    // which the composer portals in itself. Only something above it is an
    // ancestor of all of them.
    <EditorInitiativeContext.Provider value={initiativeId}>
      <EditorSubjectContext.Provider value={subject ?? null}>
        <CoreEditor
          {...props}
          readOnly={readOnly}
          extension={InitiativeExtension}
          collaboration={
            collaborative && providerFactory
              ? {
                  providerFactory,
                  username: getUserDisplayName(user, "Anonymous"),
                  cursorColor: cursorColor.current,
                  hasSynced,
                }
              : null
          }
          suggestions={
            suggestable && user
              ? {
                  by: user.id,
                  canSuggest: collaborative && Boolean(providerFactory),
                  mode: suggestable.mode,
                  onModeChange: suggestable.onModeChange,
                }
              : null
          }
          aside={
            suggestable && initiativeId !== null
              ? (row) => (
                  <DocumentSuggestions
                    subjectType={suggestable.subjectType}
                    subjectId={suggestable.subjectId}
                    initiativeId={initiativeId}
                    row={row}
                    readOnly={readOnly}
                  />
                )
              : undefined
          }
          plugins={(anchorElem) => (
            <HostPlugins>
              {!readOnly && <MentionsPlugin initiativeId={initiativeId ?? undefined} />}
              {supportsEntityMentions && !readOnly && (
                <>
                  <EntityMentionsPlugin initiativeId={initiativeId} subject={subject} />
                  <WidgetPlugin />
                </>
              )}
              <WikilinksPlugin
                initiativeId={initiativeId}
                subject={subject}
                onNavigate={onWikilinkNavigate}
              />
              {aiWriting && (
                <AIWritingPlugin
                  anchorElem={anchorElem}
                  write={(body) => (options, signal) =>
                    writeWithAi(
                      communityId,
                      { ...body, initiative_id: initiativeId },
                      options,
                      signal
                    )
                  }
                />
              )}
            </HostPlugins>
          )}
          pickerOptions={[
            // Live chips, offered where `#` is: prose only.
            ...(supportsEntityMentions
              ? [
                  ...SmartChipPickerPlugins(t, initiativeId),
                  EmbedPickerPlugin(t),
                  WidgetPickerPlugin(t),
                ]
              : []),
            ...(aiWriting ? [ContinueWritingPickerPlugin(t)] : []),
          ]}
          insertActions={insertActions}
          selectionActions={aiWriting ? <AIWritingMenu /> : null}
          readImport={readExport}
        />
      </EditorSubjectContext.Provider>
    </EditorInitiativeContext.Provider>
  );
}
