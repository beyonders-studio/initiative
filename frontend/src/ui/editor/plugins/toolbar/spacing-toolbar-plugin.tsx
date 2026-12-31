import { $isTableSelection } from "@lexical/table";
import { $getSelection, $isRangeSelection, type LexicalEditor } from "lexical";
import { type FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { DialogFooter } from "@/ui/dialog";
import {
  DropdownMenuItem,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
} from "@/ui/dropdown-menu";
import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import {
  $getSpacing,
  $selectedTextBlocks,
  $setSpacing,
  $textBlockOf,
  SINGLE_LINE,
  SPACING_LIMITS,
  type Spacing,
} from "@/ui/editor/extensions/paragraph-spacing-extension";
import { $editFormatting } from "@/ui/editor/suggestions/suggestions-extension";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { numberFormat } from "@/ui/lib/intl";

/** Google Docs' line spacings, Single and Double by name. */
const LINE_SPACINGS = [1, 1.15, 1.5, 2] as const;
const NAMED: Partial<Record<number, "spacing.single" | "spacing.double">> = {
  1: "spacing.single",
  2: "spacing.double",
};

/** What Add space before or after a paragraph sets: a line of the editor's
 *  16px text, as Word adds 12pt. */
const ADDED_SPACE = 16;

const KEYS = ["lineSpacing", "spaceBefore", "spaceAfter"] as const;
type Drawn = Record<(typeof KEYS)[number], number>;

/** The caret's paragraph, its spacing as it sets it, and as it is drawn, its
 *  style's where it sets none. */
export function $caretSpacing(editor: LexicalEditor) {
  const selection = $getSelection();
  const block =
    $isRangeSelection(selection) || $isTableSelection(selection)
      ? $textBlockOf(selection.anchor.getNode())
      : null;
  if (!block) return null;
  const own = $getSpacing(block);
  const dom = editor.getElementByKey(block.getKey());
  const style = dom ? getComputedStyle(dom) : null;
  const px = (value?: string) => {
    const number = parseFloat(value ?? "");
    return Number.isFinite(number) ? number : 0;
  };
  const line = px(style?.lineHeight) / px(style?.fontSize) / SINGLE_LINE;
  const drawn: Drawn = {
    lineSpacing: own.lineSpacing ?? (Number.isFinite(line) && line > 0 ? +line.toFixed(2) : 1),
    spaceBefore: own.spaceBefore ?? Math.round(px(style?.marginTop)),
    spaceAfter: own.spaceAfter ?? Math.round(px(style?.marginBottom)),
  };
  return { block, own, drawn };
}

/** Docs' Custom spacing: the line spacing and the space before and after,
 *  each within what a paragraph may set. */
function CustomSpacingDialog({
  initial,
  onApply,
}: {
  initial: Drawn;
  onApply: (spacing: Spacing) => void;
}) {
  const { t } = useTranslation("editor");
  const [typed, setTyped] = useState(() =>
    Object.fromEntries(KEYS.map((key) => [key, String(initial[key])]))
  );
  const values = Object.fromEntries(KEYS.map((key) => [key, Number(typed[key])])) as Drawn;
  const valid = KEYS.every((key) => {
    const [low, high] = SPACING_LIMITS[key];
    const value = values[key];
    return typed[key].trim() !== "" && value >= low && value <= high;
  });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (valid) onApply(values);
  };

  return (
    <form onSubmit={submit}>
      <div className="grid gap-4">
        {KEYS.map((key) => (
          <Field key={key} label={t(`spacing.${key}`)}>
            <Input
              type="number"
              inputMode="decimal"
              min={SPACING_LIMITS[key][0]}
              max={SPACING_LIMITS[key][1]}
              step={key === "lineSpacing" ? 0.01 : 1}
              value={typed[key]}
              onChange={(event) => setTyped((now) => ({ ...now, [key]: event.target.value }))}
            />
          </Field>
        ))}
      </div>
      <DialogFooter className="mt-4">
        <Button type="submit" disabled={!valid}>
          {t("spacing.apply")}
        </Button>
      </DialogFooter>
    </form>
  );
}

/**
 * Google Docs' Line & paragraph spacing: its line spacings, adding or
 * removing the space before and after a paragraph, and Custom spacing, for
 * each paragraph the selection touches. Read as the menu opens, so it says
 * what the caret's paragraph has now.
 */
export function SpacingItems() {
  const { t, i18n } = useTranslation("editor");
  const { activeEditor, showModal } = useToolbarContext();
  const current = activeEditor.read(() => $caretSpacing(activeEditor));
  const format = numberFormat(i18n.resolvedLanguage ?? i18n.language);

  const apply = (patch: Spacing) =>
    activeEditor.update(() => {
      $editFormatting(() => {
        for (const block of $selectedTextBlocks()) $setSpacing(block, patch);
      });
    });
  const before = current?.drawn.spaceBefore ?? 0;
  const after = current?.drawn.spaceAfter ?? 0;

  return (
    <>
      <DropdownMenuRadioGroup value={String(current?.own.lineSpacing ?? "")}>
        {LINE_SPACINGS.map((value) => {
          const name = NAMED[value];
          return (
            <DropdownMenuRadioItem
              key={value}
              value={String(value)}
              onSelect={() => apply({ lineSpacing: value })}
            >
              {name ? t(name) : format.format(value)}
            </DropdownMenuRadioItem>
          );
        })}
      </DropdownMenuRadioGroup>
      <DropdownMenuSeparator />
      <DropdownMenuItem onSelect={() => apply({ spaceBefore: before > 0 ? 0 : ADDED_SPACE })}>
        {t(before > 0 ? "spacing.removeBefore" : "spacing.addBefore")}
      </DropdownMenuItem>
      <DropdownMenuItem onSelect={() => apply({ spaceAfter: after > 0 ? 0 : ADDED_SPACE })}>
        {t(after > 0 ? "spacing.removeAfter" : "spacing.addAfter")}
      </DropdownMenuItem>
      <DropdownMenuSeparator />
      <DropdownMenuItem
        disabled={!current}
        onSelect={() =>
          current &&
          showModal(t("spacing.customTitle"), (onClose) => (
            <CustomSpacingDialog
              initial={current.drawn}
              onApply={(spacing) => {
                apply(spacing);
                onClose();
              }}
            />
          ))
        }
      >
        {t("spacing.custom")}
      </DropdownMenuItem>
    </>
  );
}
