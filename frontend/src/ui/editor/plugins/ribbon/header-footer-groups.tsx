import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import {
  $createParagraphNode,
  $createTextNode,
  $getSelection,
  $insertNodes,
  $isElementNode,
  $isRangeSelection,
  type LexicalNode,
} from "lexical";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { useEditorValue } from "@/ui/editor/editor-hooks/use-editor-value";
import {
  $createFieldNode,
  $getHeaderFooterSetup,
  $headersAndFooters,
  $setHeaderFooterSetup,
  type Field,
  type HeaderFooterPart,
  headerFooterOn,
  LAST_START,
} from "@/ui/editor/extensions/header-footer-extension";
import type { DateLook } from "@/ui/editor/field-date";
import type { HeaderFooterEditing } from "@/ui/editor/header-footer";
import { $createImageNode } from "@/ui/editor/nodes/image-node";
import { cn } from "@/ui/lib/utils";
import { RibbonButton, RibbonField, type RibbonGroup, RibbonPanel, RibbonRows } from "@/ui/ribbon";
import { RibbonIcon, type RibbonIconName } from "@/ui/ribbon-icons";

/** Whose document it is: what a ready-made header says. */
export interface Brand {
  name: string;
  /** Where its icon is shown from, where it has one. */
  icon?: string;
  /** The icon stored where the document's pictures are; null for none. */
  picture: () => Promise<string | null>;
}

/** What a ready-made header or footer is made of: fields, the brand and
 *  words. Its card draws the same pieces it puts on the page. */
type Piece = Field | "ICON" | "BRAND" | { words: string };

interface Design {
  id: string;
  align: "left" | "center" | "right";
  pieces: readonly Piece[];
}

/** The size of a ready-made header's and footer's words: 9pt. */
const SMALL = "font-size: 13px";
const ICON_SIZE = 24;

/** Put a field where the caret is, formatted as the words there are. */
export function $insertField(field: Field, date?: DateLook) {
  const selection = $getSelection();
  const node = $createFieldNode(field, date);
  if ($isRangeSelection(selection)) node.setFormat(selection.format).setStyle(selection.style);
  $insertNodes([node]);
}

function $createLine({ align, pieces }: Design, brand: Brand | undefined, icon: string | null) {
  const size = { width: ICON_SIZE, height: ICON_SIZE };
  const nodes = pieces.flatMap((piece): LexicalNode[] => {
    if (piece === "ICON")
      return icon ? [$createImageNode({ src: icon, altText: "", ...size })] : [];
    if (piece === "BRAND") {
      return [$createTextNode(`${icon ? "\u00a0 " : ""}${brand?.name ?? ""}`).setStyle(SMALL)];
    }
    const node = typeof piece === "string" ? $createFieldNode(piece) : $createTextNode(piece.words);
    return [node.setStyle(SMALL)];
  });
  return $createParagraphNode()
    .setFormat(align === "left" ? "" : align)
    .append(...nodes);
}

/** Lines of text under a header or above a footer. */
const TextLines = () => (
  <span aria-hidden className="flex flex-1 flex-col justify-center gap-1.5">
    {["w-full", "w-11/12", "w-full", "w-2/3"].map((width, line) => (
      <span key={`${line}-${width}`} className={cn("h-1 rounded-full bg-foreground/10", width)} />
    ))}
  </span>
);

/** A small page with a header or a footer on it. */
const Card = ({
  label,
  header,
  footer,
  brand,
  fileName,
  onPick,
}: {
  label: string;
  header?: Design;
  footer?: Design;
  brand?: Brand;
  fileName?: string;
  onPick: () => void;
}) => {
  const { t } = useTranslation("editor");
  const said: Partial<Record<Field, string>> = {
    PAGE: "2",
    NUMPAGES: "9",
    FILENAME: fileName || t("headerFooter.fileName"),
  };
  const draw = (piece: Piece) => {
    if (piece === "ICON") return brand?.icon ? <img src={brand.icon} alt="" /> : null;
    if (piece === "BRAND") return brand?.name;
    return typeof piece === "string" ? said[piece] : piece.words;
  };
  const line = (design: Design) => (
    <span
      className={cn(
        "flex h-4 w-full items-center whitespace-pre text-2xs [&_img]:mr-1 [&_img]:size-3.5 [&_img]:rounded-xs",
        { left: "justify-start", center: "justify-center", right: "justify-end" }[design.align]
      )}
    >
      {design.pieces.map((piece, index) => (
        // A long name gives way to the page number beside it.
        <span
          key={`${design.id}-${index}`}
          className={piece === "FILENAME" || piece === "BRAND" ? "truncate" : "shrink-0"}
        >
          {draw(piece)}
        </span>
      ))}
    </span>
  );
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      onClick={onPick}
      className="flex h-24 w-40 flex-col overflow-hidden rounded-md border bg-background px-3 py-2 text-foreground shadow-xs outline-none hover:border-primary focus-visible:ring-2 focus-visible:ring-ring"
    >
      {header ? line(header) : null}
      <TextLines />
      {footer ? line(footer) : null}
    </button>
  );
};

const Cards = ({ children }: { children: ReactNode }) => (
  <div className="grid max-h-96 w-max grid-cols-2 gap-2 overflow-y-auto p-1">{children}</div>
);

const PanelCommand = ({
  icon,
  label,
  disabled,
  onPick,
}: {
  icon: RibbonIconName;
  label: string;
  disabled?: boolean;
  onPick: () => void;
}) => (
  <Button
    type="button"
    variant="ghost"
    size="sm"
    disabled={disabled}
    className="w-full justify-start font-normal"
    onClick={onPick}
  >
    <RibbonIcon name={icon} />
    {label}
  </Button>
);

export interface HeaderFooterCommandsProps {
  headers: HeaderFooterEditing;
  brand?: Brand;
  fileName?: string;
}

const PartPanel = ({
  part,
  headers,
  brand,
  fileName,
}: HeaderFooterCommandsProps & { part: HeaderFooterPart }) => {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const { edited, open } = headers;
  const pages = edited?.part === part ? edited.pages : null;
  // The one being written in, or every one there is.
  const $chosen = () =>
    $headersAndFooters().filter(
      (node) => node.getPart() === part && (!pages || node.getPages() === pages)
    );
  const any = useEditorValue(editor, () => $chosen().length > 0);

  // Written with the fields' names where they go, whatever the word order.
  const count = t("headerFooter.pageOf", { page: "PAGE", pages: "NUMPAGES" })
    .split(/(NUMPAGES|PAGE)/)
    .filter(Boolean)
    .map((words): Piece => (words === "PAGE" || words === "NUMPAGES" ? words : { words }));
  const designs: Design[] = [
    ...(brand ? [{ id: "brand", align: "left", pieces: ["ICON", "BRAND"] } as const] : []),
    { id: "fileName", align: "left", pieces: ["FILENAME"] },
    {
      id: "fileNameAndPage",
      align: "left",
      pieces: ["FILENAME", { words: "  ·  " }, ...count],
    },
    { id: "page", align: "center", pieces: ["PAGE"] },
    { id: "pageOf", align: "right", pieces: count },
  ];

  const put = async (design: Design) => {
    // Without its icon a header still says whose it is.
    const icon = design.pieces.includes("ICON") ? await brand?.picture().catch(() => null) : null;
    open(part, {
      $write: (node) =>
        node.splice(0, node.getChildrenSize(), [$createLine(design, brand, icon ?? null)]),
    });
  };
  const words = { brand, fileName };

  return (
    <RibbonPanel icon={<RibbonIcon name={part} />} label={t(`headerFooter.${part}`)}>
      {(close) => {
        const pick = (run: () => void) => () => {
          close();
          run();
        };
        return (
          <>
            <Cards>
              {designs.map((design) => (
                <Card
                  key={design.id}
                  {...words}
                  {...{ [part]: design }}
                  label={t(`headerFooter.designs.${design.id}` as "headerFooter.designs.brand")}
                  onPick={pick(() => void put(design))}
                />
              ))}
            </Cards>
            <div className="mt-1 border-t pt-1">
              <PanelCommand
                icon="pen"
                label={t(`headerFooter.edit.${part}`)}
                onPick={pick(() => open(part))}
              />
              <PanelCommand
                icon="delete"
                label={t(`headerFooter.remove.${part}`)}
                disabled={!any}
                onPick={pick(() => {
                  if (pages) headers.close();
                  editor.update(() => {
                    for (const node of $chosen()) node.remove();
                  });
                })}
              />
            </div>
          </>
        );
      }}
    </RibbonPanel>
  );
};

/** Word's Page Number: at the top or the bottom of the page, under what is
 *  there, or at the caret. */
const PageNumberPanel = ({ headers }: Pick<HeaderFooterCommandsProps, "headers">) => {
  const { t } = useTranslation("editor");
  const add = (part: HeaderFooterPart, design: Design) =>
    headers.open(part, {
      $write: (node) => {
        const last = node.getLastChild();
        if (node.getChildrenSize() === 1 && $isElementNode(last) && last.isEmpty()) last.remove();
        node.append($createLine(design, undefined, null));
      },
    });
  return (
    <RibbonPanel icon={<RibbonIcon name="pageNumber" />} label={t("headerFooter.pageNumber")}>
      {(close) => (
        <>
          <Cards>
            {(["header", "footer"] as const).flatMap((part) =>
              (["center", "right"] as const).map((align) => {
                const design: Design = { id: align, align, pieces: ["PAGE"] };
                return (
                  <Card
                    key={`${part}-${align}`}
                    label={t(`headerFooter.numberAt.${part}.${align}`)}
                    {...{ [part]: design }}
                    onPick={() => {
                      close();
                      add(part, design);
                    }}
                  />
                );
              })
            )}
          </Cards>
          <div className="mt-1 border-t pt-1">
            {(["PAGE", "NUMPAGES"] as const).map((field) => (
              <PanelCommand
                key={field}
                icon={field === "PAGE" ? "pageNumber" : "page"}
                label={t(`headerFooter.atCaret.${field}`)}
                onPick={() => {
                  close();
                  headers.onPages(() => $insertField(field));
                }}
              />
            ))}
          </div>
        </>
      )}
    </RibbonPanel>
  );
};

/** Word's Header & Footer group, on the Insert tab. */
export const HeaderFooterCommands = (props: HeaderFooterCommandsProps) => (
  <>
    <PartPanel part="header" {...props} />
    <PartPanel part="footer" {...props} />
    <PageNumberPanel headers={props.headers} />
  </>
);

/** Which pages have a header and a footer of their own. */
const OptionsGroup = ({
  headers: { edited, open },
}: Pick<HeaderFooterCommandsProps, "headers">) => {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const setup = useEditorValue(editor, $getHeaderFooterSetup);
  return (
    <RibbonRows>
      {(["firstPage", "evenPages"] as const).map((option) => (
        <RibbonButton
          key={option}
          look="small"
          icon={<RibbonIcon name={option} />}
          label={t(`headerFooter.${option}`)}
          pressed={setup[option]}
          onClick={() => {
            const next = { ...setup, [option]: !setup[option] };
            editor.update(() => $setHeaderFooterSetup(next));
            // The page stays open, in the one it has now.
            if (edited && headerFooterOn(edited.page, next) !== edited.pages) {
              open(edited.part, { page: edited.page, $write: (node) => node.selectEnd() });
            }
          }}
        />
      ))}
    </RibbonRows>
  );
};

const NumberingGroup = () => {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const { start } = useEditorValue(editor, $getHeaderFooterSetup);
  return (
    <RibbonField
      icon={<RibbonIcon name="pageNumber" />}
      label={t("headerFooter.startAt")}
      name={t("headerFooter.startAtName")}
      value={start}
      format={String}
      step={1}
      max={LAST_START}
      onChange={(value) => editor.update(() => $setHeaderFooterSetup({ start: Math.round(value) }))}
    />
  );
};

/** The tab there is while a header or a footer is written in. */
export function useHeaderFooterGroups(headers: HeaderFooterEditing): RibbonGroup[] {
  const { t } = useTranslation("editor");
  return [
    {
      id: "fields",
      label: t("ribbon.insert"),
      node: <PageNumberPanel headers={headers} />,
    },
    { id: "options", label: t("ribbon.options"), node: <OptionsGroup headers={headers} /> },
    { id: "numbering", label: t("headerFooter.pageNumber"), node: <NumberingGroup /> },
    {
      id: "close",
      label: t("headerFooter.close"),
      node: (
        <RibbonButton
          icon={<RibbonIcon name="closePart" />}
          label={t("headerFooter.close")}
          onClick={headers.close}
        />
      ),
    },
  ];
}
