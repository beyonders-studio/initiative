import { $isLinkNode } from "@lexical/link";
import { $findMatchingParent } from "@lexical/utils";
import {
  $isElementNode,
  $isRangeSelection,
  type BaseSelection,
  type ElementFormatType,
} from "lexical";
import { ChevronDownIcon } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import {
  type AlignmentType,
  useAlignmentActions,
} from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { getSelectedNode } from "@/ui/editor/utils/get-selected-node";

/** Which alignment the caret's block carries, defaulting to the left. */
export function useCurrentAlignment(): AlignmentType {
  const [elementFormat, setElementFormat] = useState<ElementFormatType>("left");

  const $updateToolbar = (selection: BaseSelection) => {
    if (!$isRangeSelection(selection)) return;

    const node = getSelectedNode(selection);
    const parent = node.getParent();

    // A link carries no alignment of its own; the paragraph around it does.
    const matchingParent = $isLinkNode(parent)
      ? $findMatchingParent(node, (candidate) => $isElementNode(candidate) && !candidate.isInline())
      : null;

    setElementFormat(
      $isElementNode(matchingParent)
        ? matchingParent.getFormatType()
        : $isElementNode(node)
          ? node.getFormatType()
          : parent?.getFormatType() || "left"
    );
  };

  useUpdateToolbarHandler($updateToolbar);

  return (["left", "center", "right", "justify"] as const).includes(elementFormat as AlignmentType)
    ? (elementFormat as AlignmentType)
    : "left";
}

export function ElementFormatToolbarPlugin() {
  const { t } = useTranslation("editor");
  const current = useCurrentAlignment();
  const alignments = useAlignmentActions(current);

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-8 gap-0.5 px-1.5"
          aria-label={t("align")}
          title={t("align")}
        >
          {alignments.find((action) => action.active)?.icon}
          <ChevronDownIcon className="size-3 text-muted-foreground" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start">
        <DropdownMenuRadioGroup value={current}>
          {alignments.map((action) => (
            <DropdownMenuRadioItem key={action.id} value={action.id} onSelect={action.run}>
              {action.icon}
              <span>{action.label}</span>
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
