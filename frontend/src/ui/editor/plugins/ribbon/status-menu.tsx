import { type KeyboardEvent, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { StatusFields } from "@/ui/editor/editor-ui/status-pill";
import { INSERT_STATUS_COMMAND } from "@/ui/editor/extensions/status-extension";
import type { StatusColor } from "@/ui/editor/nodes/status-node";
import { RibbonSubmenu } from "@/ui/ribbon";
import { RibbonIcon } from "@/ui/ribbon-icons";

/** A menu finds an entry by its letters, moves by its arrows and keeps Tab to
 *  itself. Here those keys are for the word and the buttons. */
const keepKeys = (event: KeyboardEvent) => {
  if (event.key !== "Escape") event.stopPropagation();
};

/** A status written before it goes in. */
const NewStatus = () => {
  const { t } = useTranslation("editor");
  const { activeEditor } = useToolbarContext();
  const [word, setWord] = useState("");
  const [color, setColor] = useState<StatusColor>("neutral");
  const insert = useRef<HTMLDivElement>(null);
  const text = word.trim();

  return (
    <div className="p-2" onKeyDown={keepKeys}>
      <StatusFields
        word={word}
        color={color}
        onWord={setWord}
        onColor={setColor}
        // The entry closes the menu as it is pressed.
        onEnter={() => insert.current?.click()}
      >
        <DropdownMenuItem
          ref={insert}
          asChild
          disabled={!text}
          // The menu gives focus to what is pointed at, away from the word.
          onPointerMove={(event) => event.preventDefault()}
          onPointerLeave={(event) => event.preventDefault()}
          onSelect={() => activeEditor.dispatchCommand(INSERT_STATUS_COMMAND, { text, color })}
        >
          <Button type="button" size="sm" role="button" tabIndex={0} disabled={!text}>
            {t("insert")}
          </Button>
        </DropdownMenuItem>
      </StatusFields>
    </div>
  );
};

export const StatusMenu = () => {
  const { t } = useTranslation("editor");
  return (
    <RibbonSubmenu
      icon={<RibbonIcon name="status" className="size-4" />}
      label={t("status")}
      controls
    >
      <NewStatus />
    </RibbonSubmenu>
  );
};
