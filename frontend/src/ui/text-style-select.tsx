import { useTranslation } from "react-i18next";

import { useBlockTypeToBlockName } from "@/ui/editor/plugins/toolbar/block-format/block-format-data";
import { FieldContext } from "@/ui/field";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/ui/select";

/** A picker in a toolbar's row drawn flat, like the buttons beside it. */
export const TOOLBAR_SELECT =
  "h-8 w-auto gap-1 border-transparent px-2 shadow-none hover:bg-accent";

/** What a block of text can be, in a toolbar: text, a heading, a quote or code,
 *  of the `styles` the text has. A `value` that is none of them, a list's, reads
 *  as Normal text, the list's own button being the one pressed. */
export function TextStyleSelect<Style extends string>({
  value,
  styles,
  onPick,
  disabled,
  onOpenChange,
  onCloseAutoFocus,
}: {
  value: string;
  styles: readonly Style[];
  onPick: (style: Style) => void;
  disabled?: boolean;
  onOpenChange?: (open: boolean) => void;
  onCloseAutoFocus?: (event: Event) => void;
}) {
  const { t } = useTranslation("editor");
  const names = useBlockTypeToBlockName();
  const style = styles.find((each) => each === value) ?? "";
  const { label } = names[style || "paragraph"];

  return (
    // Not the field around the editor, whose name and error are the text's.
    <FieldContext value={null}>
      <Select
        value={style}
        disabled={disabled}
        onOpenChange={onOpenChange}
        onValueChange={(next) => onPick(next as Style)}
      >
        <SelectTrigger
          className={`${TOOLBAR_SELECT} w-32`}
          aria-label={`${t("textStyle")}: ${label}`}
        >
          <span className="truncate">{label}</span>
        </SelectTrigger>
        <SelectContent onCloseAutoFocus={onCloseAutoFocus}>
          {styles.map((each) => (
            <SelectItem key={each} value={each}>
              <div className="flex items-center gap-2 font-normal">
                {names[each].icon}
                {names[each].label}
              </div>
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </FieldContext>
  );
}
