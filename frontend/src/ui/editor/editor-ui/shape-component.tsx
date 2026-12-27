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
import { drawingFrameRotation, transformDrawingPoint } from "@quirekit/drawing-geometry";
import {
  $getNodeByKey,
  $getRoot,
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
import { PaintBucketIcon, PanelRightOpen } from "lucide-react";
import { type PointerEvent, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { ColorTrigger } from "@/ui/cell-format-controls";
import { useNestedEditorState } from "@/ui/editor/editor-hooks/use-nested-editor-state";
import {
  type FormatChange,
  FormatPanel,
  GroupHeading,
  OutlinePopover,
  useEditAltText,
  WrapPopover,
} from "@/ui/editor/editor-ui/format-controls";
import { pressedOn, Resizer } from "@/ui/editor/editor-ui/resizer";
import { drawSpacing } from "@/ui/editor/extensions/paragraph-spacing-extension";
import {
  $canWrap,
  $setFormat,
  $setWrap,
  dashArray,
  type Format,
  LINE_END_TYPES,
  type LineEnd,
  shadowCss,
  turnCss,
  type WrapMode,
} from "@/ui/editor/nodes/format-state";
import { $isShapeNode, type ShapeNode } from "@/ui/editor/nodes/shape-node";
import { SuggestionsExtension } from "@/ui/editor/suggestions/suggestions-extension";
import { colorCss, colorInk } from "@/ui/lib/colors";
import { isThemeColor, themeHex } from "@/ui/lib/theme-colors";
import { cn } from "@/ui/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";
import {
  type DrawnPath,
  drawPreset,
  formHandles,
  formTo,
  isLinePresetShape,
  isOpenPresetShape,
  isPresetShape,
} from "@/ui/preset-shapes";
import { ShapeGallery, ShapeIcon } from "@/ui/shape-gallery";
import { useFileTheme } from "@/ui/theme";
import { ToggleGroup, ToggleGroupItem } from "@/ui/toggle-group";

/** What a path is filled with: the shape's fill, or nothing, or the fill
 *  lightened or darkened where the standard asks (a cube's sides). The
 *  exports mix the same shares. */
const pathFill = (fill: string | undefined, mode: DrawnPath["fill"]) => {
  if (!fill || mode === "none") return "none";
  if (mode === "norm") return fill;
  const toward = mode.startsWith("lighten") ? "white" : "black";
  return `color-mix(in srgb, ${fill} ${mode.endsWith("Less") ? 80 : 60}%, ${toward})`;
};

/** A line's arrowheads, at its start and at its end side by side, each drawn
 *  on a short line as it would end. */
const LineEnds = ({ format, onChange }: { format: Format; onChange: FormatChange }) => {
  const { t } = useTranslation("editor");
  const id = useId();
  const ends = (["headEnd", "tailEnd"] as const).map((end) => (
    <div key={end} className="grid content-start gap-1">
      <GroupHeading id={`${id}-${end}`}>
        {t(end === "headEnd" ? "arrowStart" : "arrowEnd")}
      </GroupHeading>
      <ToggleGroup
        type="single"
        aria-labelledby={`${id}-${end}`}
        className="grid grid-cols-2"
        value={format[end]?.type ?? "none"}
        onValueChange={(type) =>
          type &&
          onChange({
            [end]:
              type === "none"
                ? null
                : { width: "med", length: "med", ...format[end], type: type as LineEnd["type"] },
          })
        }
      >
        {(["none", ...LINE_END_TYPES] as const).map((type) => {
          const sample = drawPreset("line", 40, 0, {
            [end]: type === "none" ? null : { type, width: "med", length: "med" },
          });
          const { x, width } = sample.bounds;
          return (
            <ToggleGroupItem
              key={type}
              value={type}
              size="sm"
              aria-label={t(`lineEnds.${type}`)}
              className="[&_svg]:size-auto"
            >
              <svg aria-hidden width={40} height={12} viewBox={`${x} -6 ${width} 12`}>
                <path d={sample.paths[0].d} stroke="currentColor" strokeWidth={1.5} />
                {sample.markers.map((marker, index) => (
                  <path
                    key={index}
                    d={marker.d}
                    fill={marker.paint === "fill" ? "currentColor" : "none"}
                    stroke={marker.paint === "stroke" ? "currentColor" : "none"}
                    strokeWidth={1.5}
                  />
                ))}
              </svg>
            </ToggleGroupItem>
          );
        })}
      </ToggleGroup>
    </div>
  ));
  return <div className="grid grid-cols-2 gap-3">{ends}</div>;
};

/** A shape on the page, with its text inside it. Selected, it is resized and
 *  turned by its handles, its form changed by its yellow ones, and shows its
 *  fill, its outline, the gallery to change it and its Format panel; a
 *  double click or Enter writes in it, and Escape goes back to the shape. */
export default function ShapeComponent({
  nodeKey,
  shape,
  width,
  height,
  fill,
  format: stored,
  textBody,
  textBodyState,
}: {
  nodeKey: NodeKey;
  shape: string;
  width: number;
  height: number;
  fill: string;
  format: Format;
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
  const [formatting, setFormatting] = useState<boolean | "altText">(false);
  useEditAltText(nodeKey, () => setFormatting("altText"));
  // What a drag or a slider shows before it is let go and kept.
  const [preview, setPreview] = useState<Partial<Format> | null>(null);
  const format = preview ? { ...stored, ...preview } : stored;
  const shapeRef = useRef<HTMLSpanElement | null>(null);
  const boxRef = useRef<HTMLSpanElement | null>(null);
  const textRef = useRef<HTMLSpanElement | null>(null);
  // A shape the page cannot draw, as somebody may have stored it, draws as a
  // rectangle.
  const preset = isPresetShape(shape) ? shape : "rect";
  const options = {
    adjustments: format.adjustments,
    headEnd: format.headEnd,
    tailEnd: format.tailEnd,
    strokeWidth: format.outlineWidth,
    flipHorizontal: format.flipHorizontal,
    flipVertical: format.flipVertical,
  };
  const drawn = drawPreset(preset, width, height, options);
  // A line or a connector has no inside: it is drawn as its outline,
  // in the fill's color where it has no outline of its own.
  const open = isOpenPresetShape(preset);
  // Its words, which name it; with none, its alt text does.
  const words = useMemo(() => {
    if (open || !textBodyState) return "";
    try {
      return textBody
        .parseEditorState(textBodyState)
        .read(() => $getRoot().getTextContent().trim());
    } catch {
      return "";
    }
  }, [open, textBody, textBodyState]);

  useNestedEditorState(textBody, textBodyState, editing, (next) => {
    const node = $getNodeByKey(nodeKey);
    if ($isShapeNode(node) && node.getTextBodyState() !== next) node.setTextBodyState(next);
  });

  // A text box from a Word file keeps its paragraphs' spacing.
  useEffect(() => drawSpacing(textBody, [ParagraphNode]), [textBody]);

  const change = (apply: (node: ShapeNode) => void) =>
    editor.update(() => {
      const node = $getNodeByKey(nodeKey);
      if ($isShapeNode(node)) apply(node);
    });

  const onFormat: FormatChange = ({ width: across, height: down, ...patch }, commit = true) => {
    if (!commit) {
      setPreview(patch);
      return;
    }
    setPreview(null);
    change((node) => {
      if (across !== undefined || down !== undefined) {
        node.setSize(Math.round(across ?? width), Math.round(down ?? height));
      }
      $setFormat(node, patch);
    });
  };

  // A point on the page in the shape's own pixels, as it is turned.
  const pointIn = ({ clientX, clientY }: { clientX: number; clientY: number }) => {
    const box = boxRef.current?.getBoundingClientRect();
    if (!box) return { x: 0, y: 0 };
    const rect = { x: box.left, y: box.top, width: box.width, height: box.height };
    const { x, y } = transformDrawingPoint(
      drawingFrameRotation({ rect, rotation: format.rotation }, true),
      { x: clientX, y: clientY }
    );
    return { x: ((x - box.left) * width) / box.width, y: ((y - box.top) * height) / box.height };
  };
  const handles = formHandles(preset, width, height, options);
  const moveHandle = (index: number, point: { x: number; y: number }, commit: boolean) =>
    onFormat({ adjustments: formTo(preset, width, height, options, index, point) }, commit);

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
          if (
            !pressedOn(event, shapeRef.current) ||
            textRef.current?.contains(event.target as Node)
          ) {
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
  const strokeCss = colorCss(format.outline || (open ? fill : ""));
  // The text reads on the fill; a file theme's color is worked out to its
  // hex to find what does.
  const ink = fillCss
    ? colorInk(isThemeColor(fill) && fileTheme ? themeHex(fill, fileTheme.theme) : fill)
    : undefined;
  const selected = editing && isSelected && !writing;
  const percent = (part: number, whole: number) => `${(part / whole) * 100}%`;
  const canWrap = editor.getEditorState().read(() => {
    const node = $getNodeByKey(nodeKey);
    return node !== null && $canWrap(node);
  });
  const onWrap = (mode: WrapMode) => change((node) => $setWrap(editor, node, mode));
  // Its panel is for it while it is the one selected, and edited.
  if (formatting && !(editing && isSelected)) setFormatting(false);

  return (
    <span
      ref={boxRef}
      className="relative inline-block align-middle"
      data-selected={(isEditable && (isSelected || writing)) || undefined}
    >
      {/* Turned inside its box, which keeps its place in the line. */}
      <span className="relative block" style={{ transform: turnCss(format.rotation) }}>
        <span
          ref={shapeRef}
          className={cn("relative block", selected && "ring-2 ring-primary ring-offset-2")}
          style={{ width, height }}
          onDoubleClick={editing ? write : undefined}
          {...(words
            ? { role: "group", "aria-label": words }
            : format.altText
              ? { role: "img", "aria-label": format.altText }
              : {})}
        >
          <svg
            viewBox={`0 0 ${width} ${height}`}
            preserveAspectRatio="none"
            className="absolute inset-0 size-full overflow-visible"
            style={{ filter: shadowCss(format.shadow) }}
            aria-hidden
          >
            {drawn.paths.map((path, index) => (
              <path
                key={index}
                d={path.d}
                style={{
                  fill: pathFill(fillCss, path.fill),
                  fillOpacity: format.fillOpacity,
                  stroke: path.stroke && strokeCss ? strokeCss : "none",
                }}
                strokeWidth={format.outlineWidth}
                strokeDasharray={dashArray(format.dash, format.outlineWidth)}
                strokeLinejoin="round"
                vectorEffect="non-scaling-stroke"
              />
            ))}
            {strokeCss
              ? drawn.markers.map((marker, index) => (
                  <path
                    key={index}
                    d={marker.d}
                    style={
                      marker.paint === "fill"
                        ? { fill: strokeCss, stroke: "none" }
                        : { fill: "none", stroke: strokeCss }
                    }
                    strokeWidth={format.outlineWidth}
                    strokeLinejoin="round"
                  />
                ))
              : null}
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
                skipEditableListener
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
        {selected
          ? handles.map((handle, index) => (
              <button
                key={index}
                type="button"
                aria-label={t("adjustShape")}
                className="absolute size-2.5 -translate-x-1/2 -translate-y-1/2 rotate-45 cursor-pointer border border-black bg-yellow-300 outline-none focus-visible:ring-2 focus-visible:ring-ring"
                style={{ left: handle.x, top: handle.y }}
                onPointerDown={(event) => {
                  event.preventDefault();
                  event.stopPropagation();
                  event.currentTarget.setPointerCapture(event.pointerId);
                }}
                onPointerMove={(event: PointerEvent<HTMLButtonElement>) => {
                  if (event.currentTarget.hasPointerCapture(event.pointerId)) {
                    moveHandle(index, pointIn(event), false);
                  }
                }}
                onPointerUp={(event) => {
                  if (event.currentTarget.hasPointerCapture(event.pointerId)) {
                    moveHandle(index, pointIn(event), true);
                  }
                }}
                onKeyDown={(event) => {
                  const step = event.shiftKey ? 10 : 1;
                  const by = (
                    {
                      ArrowLeft: [-step, 0],
                      ArrowRight: [step, 0],
                      ArrowUp: [0, -step],
                      ArrowDown: [0, step],
                    } as Record<string, [number, number]>
                  )[event.key];
                  if (!by) return;
                  event.preventDefault();
                  event.stopPropagation();
                  // Along the page's arrows, however it is turned.
                  const { x, y } = transformDrawingPoint(
                    drawingFrameRotation(
                      { rect: { x: 0, y: 0, width: 0, height: 0 }, rotation: format.rotation },
                      true
                    ),
                    { x: by[0], y: by[1] }
                  );
                  moveHandle(index, { x: handle.x + x, y: handle.y + y }, true);
                }}
              />
            ))
          : null}
        {selected ? (
          <Resizer
            editor={editor}
            nodeKey={nodeKey}
            elementRef={shapeRef}
            minSize={16}
            lockAspect={format.lockAspect === true}
            rotation={format.rotation}
            onRotate={(rotation, done) => onFormat({ rotation }, done)}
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
      {selected && !isResizing && !preview ? (
        <span className="absolute top-full left-0 z-10 mt-3 flex gap-0.5 rounded-md border bg-popover p-0.5 shadow-sm">
          <ColorTrigger
            icon={<PaintBucketIcon className="size-4" />}
            label={t("shapeFill")}
            value={fill}
            active={Boolean(fill)}
            onPick={(picked) => change((node) => node.setFill(picked))}
          />
          <OutlinePopover label={t("shapeOutline")} format={format} onChange={onFormat}>
            {isLinePresetShape(preset) ? <LineEnds format={format} onChange={onFormat} /> : null}
          </OutlinePopover>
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
          <WrapPopover value={format.wrap?.mode ?? "inline"} canWrap={canWrap} onChange={onWrap} />
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            aria-label={t("format")}
            title={t("format")}
            onClick={() => setFormatting(true)}
          >
            <PanelRightOpen />
          </Button>
        </span>
      ) : null}
      <FormatPanel
        open={formatting}
        onOpenChange={setFormatting}
        format={format}
        width={width}
        height={height}
        transparencyLabel={t("formatPanel.fillTransparency")}
        canWrap={canWrap}
        onWrap={onWrap}
        onChange={onFormat}
      />
    </span>
  );
}
