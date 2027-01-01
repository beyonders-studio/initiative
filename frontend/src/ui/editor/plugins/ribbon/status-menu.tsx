import { type KeyboardEvent, type PointerEvent, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { StatusWord } from "@/ui/editor/editor-ui/status-pill";
import { INSERT_STATUS_COMMAND } from "@/ui/editor/extensions/status-extension";
import { STATUS_COLORS } from "@/ui/editor/nodes/status-node";
import { Input } from "@/ui/input";
import { RibbonSubmenu } from "@/ui/ribbon";
import { RibbonIcon } from "@/ui/ribbon-icons";

/** A menu gives focus to what is pointed at, which would take it from the word
 *  being typed. */
const keepFocus = (event: PointerEvent) => event.preventDefault();

/** A status's word, then the colour that puts it in. With no word, the pill
 *  put in asks for it. */
const StatusChoices = () => {
  const { t } = useTranslation("editor");
  const { activeEditor } = useToolbarContext();
  const [typed, setTyped] = useState("");
  const field = useRef<HTMLInputElement>(null);
  const first = useRef<HTMLDivElement>(null);
  const word = typed.trim();

  const onFieldKey = (event: KeyboardEvent) => {
    if (event.key === "Escape") return;
    // The menu's own keys find an entry by its letters, and close on an arrow.
    event.stopPropagation();
    if (event.nativeEvent.isComposing) return;
    if (event.key === "ArrowDown" || event.key === "Tab") {
      event.preventDefault();
      first.current?.focus();
    } else if (event.key === "Enter") {
      event.preventDefault();
      if (word) first.current?.click();
    }
  };

  return (
    <>
      <Input
        ref={field}
        autoFocus
        value={typed}
        placeholder={t("statusPlaceholder")}
        aria-label={t("statusText")}
        className="mb-1"
        onChange={(event) => setTyped(event.target.value)}
        onKeyDown={onFieldKey}
      />
      {STATUS_COLORS.map((color, index) => {
        const name = t(`statusColors.${color}`);
        return (
          <DropdownMenuItem
            key={color}
            ref={index === 0 ? first : undefined}
            aria-label={word ? `${word}, ${name}` : name}
            className="hover:bg-accent"
            onPointerMove={keepFocus}
            onPointerLeave={keepFocus}
            onKeyDown={(event) => {
              if (index > 0 || event.key !== "ArrowUp") return;
              event.preventDefault();
              event.stopPropagation();
              field.current?.focus();
            }}
            onSelect={() =>
              activeEditor.dispatchCommand(INSERT_STATUS_COMMAND, { text: word, color })
            }
          >
            <StatusWord color={color} className="max-w-56">
              <span className="truncate">{word || name}</span>
            </StatusWord>
          </DropdownMenuItem>
        );
      })}
    </>
  );
};

export const StatusMenu = () => {
  const { t } = useTranslation("editor");
  return (
    <RibbonSubmenu icon={<RibbonIcon name="status" className="size-4" />} label={t("status")}>
      <StatusChoices />
    </RibbonSubmenu>
  );
};
