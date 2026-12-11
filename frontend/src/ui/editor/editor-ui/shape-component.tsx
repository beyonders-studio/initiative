import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { ContentEditable } from "@lexical/react/LexicalContentEditable";
import { LexicalErrorBoundary } from "@lexical/react/LexicalErrorBoundary";
import { HistoryPlugin } from "@lexical/react/LexicalHistoryPlugin";
import { LexicalNestedComposer } from "@lexical/react/LexicalNestedComposer";
import { RichTextPlugin } from "@lexical/react/LexicalRichTextPlugin";
import { useExtensionSignalValue } from "@lexical/react/useExtensionSignalValue";
import { useLexicalEditable } from "@lexical/react/useLexicalEditable";
import { useLexicalNodeSelection } from "@lexical/react/useLexicalNodeSelection";
import { mergeRegister } from "@lexical/utils";
import {
  $getNodeByKey,
  $getSelection,
  $isNodeSelection,
  $setSelection,
  CLICK_COMMAND,
  COMMAND_PRIORITY_LOW,
  KEY_BACKSPACE_COMMAND,
  KEY_DELETE_COMMAND,
  KEY_ENTER_COMMAND,
  type LexicalEditor,
  type NodeKey,
  ParagraphNode,
  RootNode,
  TextNode,
} from "lexical";
import { PaintBucketIcon, SquareIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { ColorTrigger } from "@/ui/cell-format-controls";
import { useNestedEditorState } from "@/ui/editor/editor-hooks/use-nested-editor-state";
import { Resizer } from "@/ui/editor/editor-ui/resizer";
import { $isShapeNode, type ShapeNode } from "@/ui/editor/nodes/shape-node";
import { SuggestionsExtension } from "@/ui/editor/suggestions/suggestions-extension";
import { colorCss, colorInk } from "@/ui/lib/colors";
import { isThemeColor, themeHex } from "@/ui/lib/theme-colors";
import { cn } from "@/ui/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";
import { type DrawnPath, drawPreset, isOpenPresetShape, isPresetShape } from "@/ui/preset-shapes";
import { ShapeGallery, ShapeIcon } from "@/ui/shape-gallery";
import { useFileTheme } from "@/ui/theme";

/** What a path is filled with: the shape's fill, or nothing, or the fill
 *  lightened or darkened where the standard asks (a cube's sides). The
 *  exports mix the same shares. */
const pathFill = (fill: string | undefined, mode: DrawnPath["fill"]) => {
  if (!fill || mode === "none") return "none";
  if (mode === "norm") return fill;
  const toward = mode.startsWith("lighten") ? "white" : "black";
  return `color-mix(in srgb, ${fill} ${mode.endsWith("Less") ? 80 : 60}%, ${toward})`;
};

/** A shape on the page, with its text inside it. Selected, it is resized by
 *  its handles and shows its fill, its outline and the gallery to change it;
 *  a double click or Enter writes in it, and Escape goes back to the shape. */
export default function ShapeComponent({
  nodeKey,
  shape,
  width,
  height,
  fill,
  outline,
  textBody,
  textBodyState,
}: {
  nodeKey: NodeKey;
  shape: string;
  width: number;
  height: number;
  fill: string;
  outline: string;
  textBody: LexicalEditor;
  textBodyState: string;
}) {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const isEditable = useLexicalEditable();
  // A suggestion carries words, not shapes: a shape changes only while editing.
  const mode = useExtensionSignalValue(SuggestionsExtension, "mode");
  const editing = isEditable && mode === "editing";
  const fileTheme = useFileTheme();
  const [isSelected, setSelected, clearSelection] = useLexicalNodeSelection(nodeKey);
  const [writing, setWriting] = useState(false);
  const [isResizing, setIsResizing] = useState(false);
  const [picking, setPicking] = useState(false);
  const shapeRef = useRef<HTMLSpanElement | null>(null);
  const textRef = useRef<HTMLSpanElement | null>(null);
  // A shape the page cannot draw, as somebody may have stored it, draws as a
  // rectangle.
  const preset = isPresetShape(shape) ? shape : "rect";
  const drawn = useMemo(() => drawPreset(preset, width, height), [preset, width, height]);
  // A line, an arc or a bracket has no inside: it is drawn as its outline,
  // in the fill's color where it has no outline of its own.
  const open = isOpenPresetShape(preset);

  useNestedEditorState(textBody, textBodyState, (next) => {
    const node = $getNodeByKey(nodeKey);
    if ($isShapeNode(node) && node.getTextBodyState() !== next) node.setTextBodyState(next);
  });

  const change = (apply: (node: ShapeNode) => void) =>
    editor.update(() => {
      const node = $getNodeByKey(nodeKey);
      if ($isShapeNode(node)) apply(node);
    });

  const write = () => {
    if (open) return;
    setWriting(true);
    textBody.focus();
  };

  useEffect(() => {
    if (!isEditable) return;
    const $onDelete = (event: KeyboardEvent) => {
      const selection = $getSelection();
      if (!isSelected || !$isNodeSelection(selection)) return false;
      event.preventDefault();
      // Everything selected with it goes too: a picture Shift-selected beside it.
      selection.deleteNodes();
      return true;
    };
    return mergeRegister(
      editor.registerCommand<MouseEvent>(
        CLICK_COMMAND,
        (event) => {
          const target = event.target as Node;
          if (!shapeRef.current?.contains(target) || textRef.current?.contains(target)) {
            return false;
          }
          if (!event.shiftKey) clearSelection();
          setSelected(true);
          return true;
        },
        COMMAND_PRIORITY_LOW
      ),
      editor.registerCommand(KEY_DELETE_COMMAND, $onDelete, COMMAND_PRIORITY_LOW),
      editor.registerCommand(KEY_BACKSPACE_COMMAND, $onDelete, COMMAND_PRIORITY_LOW),
      editor.registerCommand(
        KEY_ENTER_COMMAND,
        (event) => {
          const selection = $getSelection();
          if (
            open ||
            !isSelected ||
            !$isNodeSelection(selection) ||
            selection.getNodes().length !== 1
          ) {
            return false;
          }
          event?.preventDefault();
          $setSelection(null);
          setWriting(true);
          textBody.focus();
          return true;
        },
        COMMAND_PRIORITY_LOW
      )
    );
  }, [editor, isEditable, isSelected, setSelected, clearSelection, textBody, open]);

  const fillCss = open ? undefined : colorCss(fill);
  const strokeCss = colorCss(outline || (open ? fill : ""));
  // The text reads on the fill; a file theme's color is worked out to its
  // hex to find what does.
  const ink = fillCss
    ? colorInk(isThemeColor(fill) && fileTheme ? themeHex(fill, fileTheme.theme) : fill)
    : undefined;
  const selected = editing && isSelected && !writing;
  const percent = (part: number, whole: number) => `${(part / whole) * 100}%`;

  return (
    <span className="relative inline-block align-middle">
      <span
        ref={shapeRef}
        className={cn("relative block", selected && "ring-2 ring-primary ring-offset-2")}
        style={{ width, height }}
        onDoubleClick={editing ? write : undefined}
      >
        <svg
          viewBox={`0 0 ${width} ${height}`}
          preserveAspectRatio="none"
          className="absolute inset-0 size-full overflow-visible"
          aria-hidden
        >
          {drawn.paths.map((path, index) => (
            <path
              key={index}
              d={path.d}
              style={{
                fill: pathFill(fillCss, path.fill),
                stroke: path.stroke && strokeCss ? strokeCss : "none",
              }}
              strokeWidth={1.5}
              strokeLinejoin="round"
              vectorEffect="non-scaling-stroke"
            />
          ))}
        </svg>
        {/* Being written, the text takes the pointer; otherwise a click on
            the shape selects it. An open shape holds no text. */}
        {open ? null : (
          <span
            ref={textRef}
            className={cn(
              "absolute flex items-center justify-center overflow-hidden text-center",
              isEditable && !writing && "pointer-events-none"
            )}
            style={{
              left: percent(drawn.text.left, width),
              top: percent(drawn.text.top, height),
              width: percent(drawn.text.right - drawn.text.left, width),
              height: percent(drawn.text.bottom - drawn.text.top, height),
              color: ink,
            }}
            onBlur={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget)) setWriting(false);
            }}
            onKeyDown={(event) => {
              if (event.key !== "Escape") return;
              editor.update(() => {
                setSelected(true);
                editor.getRootElement()?.focus();
              });
            }}
          >
            <LexicalNestedComposer
              initialEditor={textBody}
              initialNodes={[RootNode, TextNode, ParagraphNode]}
            >
              <HistoryPlugin />
              <RichTextPlugin
                contentEditable={
                  <ContentEditable
                    aria-label={t("shapeText")}
                    className="w-full cursor-text whitespace-pre-wrap break-words p-1 text-sm outline-none"
                  />
                }
                ErrorBoundary={LexicalErrorBoundary}
              />
            </LexicalNestedComposer>
          </span>
        )}
      </span>
      {selected && !isResizing ? (
        <span className="absolute top-full left-0 z-10 mt-3 flex gap-0.5 rounded-md border bg-popover p-0.5 shadow-sm">
          <ColorTrigger
            icon={<PaintBucketIcon className="size-4" />}
            label={t("shapeFill")}
            value={fill}
            active={Boolean(fill)}
            onPick={(picked) => change((node) => node.setFill(picked))}
          />
          <ColorTrigger
            icon={<SquareIcon className="size-4" />}
            label={t("shapeOutline")}
            value={outline}
            active={Boolean(outline)}
            onPick={(picked) => change((node) => node.setOutline(picked))}
          />
          <Popover open={picking} onOpenChange={setPicking}>
            <PopoverTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label={t("changeShape")}
                title={t("changeShape")}
              >
                <ShapeIcon shape={preset} width={16} height={12} />
              </Button>
            </PopoverTrigger>
            <PopoverContent align="start" className="w-80">
              <ShapeGallery
                value={preset}
                withOpen
                onPick={(picked) => {
                  setPicking(false);
                  change((node) => node.setShape(picked));
                }}
              />
            </PopoverContent>
          </Popover>
        </span>
      ) : null}
      {selected ? (
        <Resizer
          editor={editor}
          elementRef={shapeRef}
          minSize={16}
          onResizeStart={() => setIsResizing(true)}
          onResizeEnd={(nextWidth, nextHeight) => {
            // Hidden a moment longer, so the click that ends the drag does
            // not land on the shape.
            setTimeout(() => setIsResizing(false), 200);
            change((node) => node.setSize(Math.round(nextWidth), Math.round(nextHeight)));
          }}
        />
      ) : null}
    </span>
  );
}
