import { useExtensionSignalValue } from "@lexical/react/useExtensionSignalValue";
import { $isRangeSelection } from "lexical";
import {
  CheckCheckIcon,
  CheckIcon,
  ChevronDownIcon,
  ChevronUpIcon,
  MessageSquareCheckIcon,
  PencilLineIcon,
  XIcon,
} from "lucide-react";
import { type JSX, useState } from "react";
import { useTranslation } from "react-i18next";

import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { withShortcut } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import {
  COMMENT_ON_SELECTION_COMMAND,
  SuggestionsExtension,
} from "@/ui/editor/suggestions/suggestions-extension";
import { useSuggestions } from "@/ui/editor/suggestions/use-suggestions";
import { RibbonButton, type RibbonGroup, RibbonRows } from "@/ui/ribbon";
import { RibbonIcon } from "@/ui/ribbon-icons";

/** Word's New Comment, on the selected words. It needs the live document,
 *  as suggesting does. */
export const CommentButton = () => {
  const { t } = useTranslation("editor");
  const { activeEditor } = useToolbarContext();
  const canSuggest = useExtensionSignalValue(SuggestionsExtension, "canSuggest");
  const [selected, setSelected] = useState(false);
  useUpdateToolbarHandler((selection) =>
    setSelected($isRangeSelection(selection) && !selection.isCollapsed())
  );
  return (
    <RibbonButton
      icon={<RibbonIcon name="comment" />}
      label={t("wordComments.insert")}
      disabled={!canSuggest || !selected}
      title={
        canSuggest
          ? selected
            ? withShortcut(t("wordComments.insert"), "Alt+M")
            : t("wordComments.selectWords")
          : t("wordComments.needsLive")
      }
      onClick={() => activeEditor.dispatchCommand(COMMENT_ON_SELECTION_COMMAND, undefined)}
    />
  );
};

/** Previous and Next, through `entries` in the text's order. Both groups have
 *  the pair, so each says aloud which kind it walks. */
const Walk = ({
  kind,
  entries,
}: {
  kind: "comment" | "suggestion";
  entries: readonly { id: string; key: string }[];
}) => {
  const { t } = useTranslation("editor");
  const { step } = useSuggestions();
  return (
    <>
      <RibbonButton
        look="small"
        icon={<ChevronUpIcon />}
        label={t("review.previous")}
        aria-label={t(`review.previousOf.${kind}`)}
        disabled={entries.length === 0}
        onClick={() => step(entries, false)}
      />
      <RibbonButton
        look="small"
        icon={<ChevronDownIcon />}
        label={t("review.next")}
        aria-label={t(`review.nextOf.${kind}`)}
        disabled={entries.length === 0}
        onClick={() => step(entries, true)}
      />
    </>
  );
};

const CommentsGroup = () => {
  const { t } = useTranslation("editor");
  const { mode, commented, wordComments, resolvedShown, setResolvedShown } = useSuggestions();
  const comments = [...wordComments.values()];
  const shown = commented.filter(({ id }) => {
    const comment = wordComments.get(id);
    return comment !== undefined && (!comment.resolved || resolvedShown);
  });
  return (
    <>
      {mode === "viewing" ? null : <CommentButton />}
      <RibbonRows>
        <Walk kind="comment" entries={shown} />
        <RibbonButton
          look="small"
          icon={<MessageSquareCheckIcon />}
          label={t("wordComments.showResolved")}
          pressed={resolvedShown}
          disabled={!comments.some((comment) => comment.resolved)}
          onClick={() => setResolvedShown(!resolvedShown)}
        />
      </RibbonRows>
    </>
  );
};

const ChangesGroup = () => {
  const { t } = useTranslation("editor");
  const { mode, list, hidden, chosen, canSettle, shown, setShown, ...suggestions } =
    useSuggestions();
  const settles = canSettle && mode !== "viewing";
  const picked = list.some((each) => each.id === chosen);
  return (
    <>
      <RibbonButton
        icon={<CheckIcon />}
        label={t("suggestions.accept")}
        disabled={!settles || !picked}
        title={picked ? undefined : t("review.pickFirst")}
        onClick={() => suggestions.settlePicked(true)}
      />
      <RibbonButton
        icon={<XIcon />}
        label={t("suggestions.reject")}
        disabled={!settles || !picked}
        title={picked ? undefined : t("review.pickFirst")}
        onClick={() => suggestions.settlePicked(false)}
      />
      <RibbonRows>
        <Walk kind="suggestion" entries={hidden ? [] : list} />
        {mode === "viewing" ? (
          <RibbonButton
            look="small"
            icon={<PencilLineIcon />}
            label={t("suggestions.margin")}
            pressed={shown}
            disabled={list.length === 0}
            onClick={() => setShown(!shown)}
          />
        ) : null}
      </RibbonRows>
      {settles ? (
        <RibbonRows>
          <RibbonButton
            look="small"
            icon={<CheckCheckIcon />}
            label={t("suggestions.acceptAll")}
            disabled={list.length === 0}
            onClick={suggestions.acceptAll}
          />
          <RibbonButton
            look="small"
            icon={<XIcon />}
            label={t("suggestions.rejectAll")}
            disabled={list.length === 0}
            onClick={suggestions.rejectAll}
          />
        </RibbonRows>
      ) : null}
    </>
  );
};

/** Review, as Word has it: the comments on words, and the suggestions. */
export function useReviewGroups(): RibbonGroup[] {
  const { t } = useTranslation("editor");
  const group = (id: "comments" | "changes", node: JSX.Element) => ({
    id,
    label: t(`ribbon.${id}`),
    node,
  });
  return [group("comments", <CommentsGroup />), group("changes", <ChangesGroup />)];
}
