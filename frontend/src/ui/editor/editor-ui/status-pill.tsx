import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { useLexicalEditable } from "@lexical/react/useLexicalEditable";
import { $addUpdateTag, $getNodeByKey, type NodeKey, SKIP_DOM_SELECTION_TAG } from "lexical";
import { Check, Trash2 } from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { CHIP_TONE_CLASSES } from "@/ui/editor/editor-ui/chip-tones";
import { $isStatusNode, STATUS_COLORS, type StatusColor } from "@/ui/editor/nodes/status-node";
import { cn } from "@/ui/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";

/** The same pill a smart chip is, so the two sit together in one table. */
const PILL =
  "mx-[0.15em] inline-flex items-center rounded-[0.25em] px-[0.4em] py-[0.15em] align-baseline font-medium text-[0.85em] uppercase tracking-wide";

/** The theme's own preset of each colour, a wash of it with the word in it, as
 *  a smart chip for a task's status is drawn. */
function pillStyle(color: StatusColor) {
  if (color === "neutral") return undefined;
  const preset = `var(--preset-${color})`;
  return { backgroundColor: `color-mix(in oklab, ${preset} 15%, transparent)`, color: preset };
}

interface StatusFieldsProps {
  word: string;
  color: StatusColor;
  onWord: (word: string) => void;
  onColor: (color: StatusColor) => void;
  onEnter: () => void;
  /** What goes beside the pill. */
  children?: ReactNode;
}

/** A status to write: the pill itself, typed in, and its colours under it. */
export function StatusFields({
  word,
  color,
  onWord,
  onColor,
  onEnter,
  children,
}: StatusFieldsProps) {
  const { t } = useTranslation("editor");
  const placeholder = t("statusPlaceholder");
  return (
    <div className="space-y-3">
      <div className="flex min-h-8 items-center justify-between gap-3">
        <span
          className={cn(
            PILL,
            // As large as a phone needs not to zoom in on it.
            "mx-0 inline-grid min-w-0 max-w-64 text-base focus-within:ring-1 focus-within:ring-ring sm:text-sm",
            color === "neutral" && CHIP_TONE_CLASSES.neutral
          )}
          style={pillStyle(color)}
        >
          {/* The word again, unseen, which the pill is as wide as. */}
          <span
            aria-hidden
            className="invisible col-start-1 row-start-1 overflow-hidden whitespace-pre pr-0.5"
          >
            {word || placeholder}
          </span>
          <input
            // biome-ignore lint/a11y/noAutofocus: opened to type the word
            autoFocus
            size={1}
            value={word}
            placeholder={placeholder}
            aria-label={t("statusText")}
            autoComplete="off"
            className="col-start-1 row-start-1 w-full min-w-0 bg-transparent uppercase tracking-wide outline-none placeholder:text-current placeholder:opacity-70"
            onChange={(event) => onWord(event.target.value)}
            onKeyDown={(event) => {
              if (event.key !== "Enter" || event.nativeEvent.isComposing) return;
              event.preventDefault();
              onEnter();
            }}
          />
        </span>
        {children}
      </div>
      <div className="flex gap-2">
        {STATUS_COLORS.map((option) => (
          <button
            key={option}
            type="button"
            aria-label={t(`statusColors.${option}`)}
            title={t(`statusColors.${option}`)}
            aria-pressed={option === color}
            // The word keeps the caret, and a phone its keyboard.
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => onColor(option)}
            className={cn(
              "flex size-7 items-center justify-center rounded border border-current focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
              option === "neutral" && CHIP_TONE_CLASSES.neutral
            )}
            style={pillStyle(option)}
          >
            {option === color ? <Check aria-hidden className="size-4" /> : null}
          </button>
        ))}
      </div>
    </div>
  );
}

interface StatusPillProps {
  nodeKey: NodeKey;
  text: string;
  color: StatusColor;
}

/** A status on the page. For somebody who may edit, clicking it opens the
 * word and the colour to change; a new, empty one opens that way at once,
 * and one closed with no word is taken away. */
export function StatusPill({ nodeKey, text, color }: StatusPillProps) {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const isEditable = useLexicalEditable();
  const [open, setOpen] = useState(() => isEditable && text === "");
  const [draft, setDraft] = useState(text);
  // Held here as well as on the node: a new status has no word yet, and a
  // status with no word is removed, so the colour waits for one.
  const [draftColor, setDraftColor] = useState(color);

  // Closed, the draft is what the node holds.
  if (!open && (draft !== text || draftColor !== color)) {
    setDraft(text);
    setDraftColor(color);
  }

  const update = (nextText: string, nextColor: StatusColor, writing = false) => {
    editor.update(() => {
      // The word being typed keeps the caret, which the page would take.
      if (writing) $addUpdateTag(SKIP_DOM_SELECTION_TAG);
      const node = $getNodeByKey(nodeKey);
      if (!$isStatusNode(node)) return;
      if (nextText.trim() === "") {
        node.remove();
      } else {
        node.setStatus(nextText.trim(), nextColor);
      }
    });
  };

  const close = (nextOpen: boolean) => {
    setOpen(nextOpen);
    if (!nextOpen) {
      update(draft, draftColor);
    }
  };

  const pick = (option: StatusColor) => {
    setDraftColor(option);
    // Shown at once where there is a word to show it on.
    if (draft.trim() !== "") {
      update(draft, option, true);
    }
  };

  const shown = open ? draftColor : color;

  const pill = (
    <span
      className={cn(PILL, shown === "neutral" && CHIP_TONE_CLASSES.neutral)}
      style={pillStyle(shown)}
    >
      {text || t("statusPlaceholder")}
    </span>
  );

  if (!isEditable) {
    return pill;
  }

  return (
    <Popover open={open} onOpenChange={close}>
      <PopoverTrigger asChild>
        <button type="button" className="cursor-pointer" aria-label={t("editStatus")}>
          {pill}
        </button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        className="w-64 space-y-3 p-3"
        // Only a click elsewhere, Escape or Enter closes it. Focus moving
        // away is not a reason: the menu a new status was inserted from
        // hands focus back to its own button as it closes, which would shut
        // the editor the moment it opened.
        onFocusOutside={(event) => event.preventDefault()}
      >
        <StatusFields
          word={draft}
          color={draftColor}
          onWord={setDraft}
          onColor={pick}
          onEnter={() => close(false)}
        />
        <Button
          variant="ghost"
          size="sm"
          className="w-full justify-start text-destructive"
          onClick={() => {
            setOpen(false);
            update("", color);
          }}
        >
          <Trash2 className="size-4" />
          {t("removeStatus")}
        </Button>
      </PopoverContent>
    </Popover>
  );
}
