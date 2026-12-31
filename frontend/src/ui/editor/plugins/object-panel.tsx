/**
 * The panel beside the page for its pictures and shapes: Layers, what is over
 * what, and Format, how what is selected looks. On a phone, and on a notice,
 * it comes up from the bottom.
 */

import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { useExtensionSignalValue } from "@lexical/react/useExtensionSignalValue";
import { $getNodeByKey, KEY_DELETE_COMMAND, KEY_DOWN_COMMAND, type LexicalEditor } from "lexical";
import { Unlock, X } from "lucide-react";
import { type KeyboardEvent, useEffect, useEffectEvent, useLayoutEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { scrollPortOf, stickyHeaderOffset } from "@/ui/editor/DocumentOutline";
import { useEditorValue } from "@/ui/editor/editor-hooks/use-editor-value";
import { type FormatChange, FormatPanel } from "@/ui/editor/editor-ui/format-controls";
import { ImagesExtension } from "@/ui/editor/extensions/images-extension";
import { LayersExtension } from "@/ui/editor/extensions/layers-extension";
import {
  $changeFormat,
  $isObjectNode,
  $isOneGroup,
  $layers,
  $lineUp,
  $moveLayers,
  $objectFormat,
  $placeOf,
  $selectedObjects,
  $selectObjects,
  $units,
  boxOf,
  type ObjectFormat,
  type ObjectNode,
  pageAt,
} from "@/ui/editor/layers";
import { $canWrap, $getFormat, $setFormat, shadowCss } from "@/ui/editor/nodes/format-state";
import { $isShapeNode, type ShapeNode } from "@/ui/editor/nodes/shape-node";
import { useArrangeActions, useWrapActions } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { type LayerItem, type LayerSide, LayersList } from "@/ui/layers-list";
import { colorCss } from "@/ui/lib/colors";
import { cn } from "@/ui/lib/utils";
import {
  drawPreset,
  isLinePresetShape,
  isOpenPresetShape,
  isPresetShape,
} from "@/ui/preset-shapes";
import { Sheet, SheetContent, SheetTitle } from "@/ui/sheet";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/ui/tabs";
import { themeVariables, useFileTheme } from "@/ui/theme";

/** What one looks like, as plain data: a picture's address, or a shape. */
interface Look {
  src: string;
  shape: string;
  fill: string;
  outline: string;
}

interface Item extends Look {
  key: string;
  /** The name it was given, else its alt text or its words, else what kind of
   *  thing it is. */
  name: string;
  hidden: boolean;
  locked: boolean;
  fixed: boolean;
}

interface Listed {
  group: { id: string; name: string } | null;
  parts: Item[];
}

const $lookOf = (node: ObjectNode): Look =>
  $isShapeNode(node)
    ? { src: "", shape: node.__shape, fill: node.__fill, outline: $getFormat(node).outline }
    : { src: node.getSrc(), shape: "", fill: "", outline: "" };

/** A shape's words: every text in what it keeps of its own editor. */
const wordsOf = (node: ShapeNode): string => {
  const words: string[] = [];
  JSON.parse(node.getTextBodyState() || "null", (key, value) => {
    if (key === "text" && typeof value === "string") words.push(value);
    return value;
  });
  return words.join(" ").trim().slice(0, 100);
};

const presetOf = (shape: string) => (isPresetShape(shape) ? shape : "rect");

/** What one looks like, drawn `size` px at most. */
const Drawing = ({ look, size, shadowed }: { look: Look; size: number; shadowed?: boolean }) => {
  const images = useExtensionDependency(ImagesExtension).config;
  if (!look.shape) {
    return (
      <img
        src={images.resolveSrc(look.src, "display")}
        alt=""
        referrerPolicy="no-referrer"
        className="object-contain"
        style={{ maxWidth: size, maxHeight: size, filter: shadowCss(shadowed ?? false) }}
      />
    );
  }
  const preset = presetOf(look.shape);
  const open = isOpenPresetShape(preset);
  const [fill, outline] = [colorCss(look.fill), colorCss(look.outline)];
  const line = outline ?? (open ? fill : undefined) ?? (fill ? undefined : "currentColor");
  return (
    <svg
      aria-hidden
      viewBox={`-2 -2 ${size + 4} ${size + 4}`}
      width={size}
      height={size}
      style={{ filter: shadowCss(shadowed ?? false) }}
    >
      {drawPreset(preset, size, size).paths.map((path, index) => (
        <path
          key={index}
          d={path.d}
          fill={open || path.fill === "none" || !fill ? "none" : fill}
          stroke={path.stroke && line ? line : "none"}
          strokeWidth={1.5}
        />
      ))}
    </svg>
  );
};

/** The layers to list, front first: all of them, or in Page layout those of
 *  the page in view. Kept up as the document changes and is scrolled. */
function useLayers(editor: LexicalEditor, paged: boolean) {
  const { t } = useTranslation(["editor", "ui"]);
  const [listed, setListed] = useState<Record<LayerSide, Listed[]>>({
    front: [],
    text: [],
    behind: [],
  });
  const read = useEffectEvent(() => {
    const root = editor.getRootElement();
    if (!root) return;
    const sheets = paged
      ? [...(root.closest("[data-pages]")?.querySelectorAll("[data-page-sheet]") ?? [])].map(
          (sheet) => sheet.getBoundingClientRect()
        )
      : [];
    const next = editor.read(() => {
      // One that is hidden has no box; the block it is in has its place.
      const boxFor = (node: ObjectNode) =>
        boxOf(editor, node.getKey()) ??
        editor.getElementByKey(node.getTopLevelElementOrThrow().getKey())?.getBoundingClientRect();
      const port = scrollPortOf(root);
      const top = (port?.getBoundingClientRect().top ?? 0) + (port ? stickyHeaderOffset(port) : 0);
      const bottom = Math.min(port?.getBoundingClientRect().bottom ?? Infinity, window.innerHeight);
      const [first] = $selectedObjects();
      const box = first && boxOf(editor, first.getKey());
      const shown = box && box.top < bottom && box.bottom > top;
      const page = pageAt(sheets, shown ? box : new DOMRect(0, (top + bottom) / 2, 0, 0));
      const onPage = (node: ObjectNode) => {
        const own = sheets.length > 1 ? boxFor(node) : null;
        return !own || Math.max(0, pageAt(sheets, own)) === Math.max(0, page);
      };
      const itemOf = (node: ObjectNode): Item => {
        const { name, altText, hidden, locked } = $getFormat(node);
        const shape = $isShapeNode(node);
        return {
          ...$lookOf(node),
          key: node.getKey(),
          name:
            name ||
            (shape ? altText || wordsOf(node) : node.getAltText()) ||
            (shape ? t(`ui:presetShapes.names.${presetOf(node.__shape)}`) : t("editor:picture")),
          hidden,
          locked,
          fixed: !$canWrap(node),
        };
      };
      const layers = $layers();
      const list = (nodes: ObjectNode[], side: LayerSide): Listed[] =>
        (side === "text" ? nodes.map((node) => [node]) : $units(nodes)).map((unit) => ({
          group: $isOneGroup(unit) ? $getFormat(unit[0]).group : null,
          parts: unit.map(itemOf),
        }));
      return {
        front: list(layers.front.filter(onPage), "front"),
        text: list(layers.text.filter(onPage), "text"),
        behind: list(layers.behind.filter(onPage), "behind"),
      };
    });
    setListed((was) => (JSON.stringify(was) === JSON.stringify(next) ? was : next));
  });
  useEffect(() => {
    let frame = 0;
    const later = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => read());
    };
    read();
    const unwatch = editor.registerUpdateListener(later);
    // Whatever scrolls the page.
    document.addEventListener("scroll", later, { capture: true, passive: true });
    window.addEventListener("resize", later);
    return () => {
      cancelAnimationFrame(frame);
      unwatch();
      document.removeEventListener("scroll", later, { capture: true });
      window.removeEventListener("resize", later);
    };
  }, [editor]);
  return listed;
}

const LayersTab = ({ paged }: { paged: boolean }) => {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const listed = useLayers(editor, paged);
  const selected = useEditorValue(editor, () => $selectedObjects().map((node) => node.getKey()));
  const $nodes = (keys: readonly string[]) =>
    keys.map((key) => $getNodeByKey(key)).filter($isObjectNode);
  const setAll = (keys: readonly string[], patch: Parameters<typeof $setFormat>[1]) =>
    editor.update(() => {
      for (const node of $nodes(keys)) $setFormat(node, patch);
    });
  const items = (side: LayerSide): LayerItem[] =>
    listed[side].map(({ group, parts }) => {
      const layers = parts.map((part) => ({
        ...part,
        id: part.key,
        drawing: <Drawing look={part} size={24} />,
      }));
      return group
        ? { id: group.id, name: group.name || t("arrange.groupName"), parts: layers }
        : layers[0];
    });
  const [front, text, behind] = [items("front"), items("text"), items("behind")];
  if (!front.length && !text.length && !behind.length) {
    return <p className="text-muted-foreground text-sm">{t("arrange.none")}</p>;
  }
  return (
    <LayersList
      front={front}
      text={text}
      behind={behind}
      selected={selected}
      onSelect={(keys) => {
        editor.update(() => $selectObjects(keys));
        editor.getElementByKey(keys[0])?.scrollIntoView({ block: "nearest" });
      }}
      onMove={(keys, to) => editor.update(() => $moveLayers(editor, $nodes(keys), to))}
      onRename={(item, name) => {
        if (!("parts" in item)) {
          setAll([item.id], { name });
          return;
        }
        editor.update(() => {
          for (const node of $nodes(item.parts.map(({ id }) => id))) {
            const { group } = $getFormat(node);
            if (group) $setFormat(node, { group: { ...group, name } });
          }
        });
      }}
      onHide={(keys, hidden) => setAll(keys, { hidden })}
      onLock={(keys, locked) => setAll(keys, { locked })}
    />
  );
};

const FormatTab = ({ altTextFocused }: { altTextFocused: boolean }) => {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const { preview } = useExtensionDependency(LayersExtension).output;
  const previewed = useExtensionSignalValue(LayersExtension, "preview");
  const wraps = useWrapActions();
  const arrange = useArrangeActions();
  const about = useEditorValue(editor, () => {
    const nodes = $selectedObjects(true);
    const [first] = nodes;
    if (!first) return null;
    const formats = nodes.map((node) => $objectFormat(editor, node));
    const [format] = formats;
    const { wrap } = format;
    const said = Object.keys(format) as (keyof ObjectFormat)[];
    const presets = nodes.filter($isShapeNode).map((node) => presetOf(node.__shape));
    return {
      key: nodes.map((node) => node.getKey()).join(),
      look: $lookOf(first),
      format,
      varies: said.filter((name) =>
        formats.some((other) => JSON.stringify(other[name]) !== JSON.stringify(format[name]))
      ),
      outlined: formats.some(({ outline }) => Boolean(outline)),
      count: nodes.length,
      filled: presets.some((preset) => !isOpenPresetShape(preset)),
      lines: presets.some(isLinePresetShape),
      pictures: presets.length < nodes.length,
      place: nodes.length === 1 && wrap && "x" in wrap && $canWrap(first) ? wrap : null,
      together: nodes.length > 1 && nodes.every($placeOf),
    };
  });
  const locked = useEditorValue(editor, () => $selectedObjects().length > 0) && !about;
  // Let go of without a last change, as when the panel closes mid drag.
  useEffect(
    () => () => {
      preview.value = null;
    },
    [preview]
  );
  if (!about) {
    return (
      <div className="grid gap-3">
        <p className="text-muted-foreground text-sm">
          {t(locked ? "arrange.locked" : "arrange.nothingSelected")}
        </p>
        {locked ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() =>
              editor.update(() => {
                for (const node of $selectedObjects()) $setFormat(node, { locked: false });
              })
            }
          >
            <Unlock className="size-4" />
            {t("arrange.unlock")}
          </Button>
        ) : null}
      </div>
    );
  }
  const onChange: FormatChange = ({ width, height, fill, shape, ...patch }, commit = true) => {
    preview.value = commit ? null : patch;
    if (!commit) return;
    const change = Object.fromEntries(
      Object.entries({ width, height, fill, shape, ...patch }).filter(
        ([, value]) => value !== undefined
      )
    );
    editor.update(() => {
      for (const node of $selectedObjects(true)) $changeFormat(editor, node, change);
    });
  };
  return (
    <FormatPanel
      // What was typed for one is not left in the box for the next.
      key={about.key}
      about={{
        ...about,
        format: { ...about.format, ...previewed },
        sample: (shadowed) => <Drawing look={about.look} size={40} shadowed={shadowed} />,
      }}
      wraps={wraps ?? []}
      arrange={(arrange ?? []).filter(
        ({ id, disabled }) => !disabled && (id === "group" || id === "ungroup")
      )}
      altTextFocused={altTextFocused}
      onLineUp={(edge) => editor.update(() => $lineUp(editor, edge))}
      onChange={onChange}
    />
  );
};

/** How much of the scrollport the panel has, under what sticks to its top. */
const useRoom = (panel: HTMLElement | null) => {
  const [room, setRoom] = useState<{ top: number; height: number | undefined }>({
    top: 0,
    height: undefined,
  });
  useLayoutEffect(() => {
    const port = panel && scrollPortOf(panel);
    if (!port || typeof ResizeObserver === "undefined") return;
    const measure = () => {
      const top = stickyHeaderOffset(port);
      const height = Math.min(port.clientHeight, window.innerHeight) - top;
      setRoom((was) => (was.top === top && was.height === height ? was : { top, height }));
    };
    const observer = new ResizeObserver(measure);
    observer.observe(port);
    for (const bar of port.querySelectorAll("[data-editor-toolbar]")) observer.observe(bar);
    return () => observer.disconnect();
  }, [panel]);
  return room;
};

export function ObjectPanel({
  docked,
  paged,
}: {
  /** Beside the page, where there is room; or over its foot. */
  docked: boolean;
  /** The document is on its pages. */
  paged: boolean;
}) {
  const { t } = useTranslation(["editor", "ui"]);
  const [editor] = useLexicalComposerContext();
  const { panel } = useExtensionDependency(LayersExtension).output;
  const open = useExtensionSignalValue(LayersExtension, "panel");
  const [element, setElement] = useState<HTMLElement | null>(null);
  const { top, height } = useRoom(element);
  const fileTheme = useFileTheme();
  if (!open) return null;
  const close = () => {
    panel.value = null;
  };
  const tab = open === "layers" ? "layers" : "format";
  // What is selected is worked on with the page's own keys from here too.
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.target instanceof Element && event.target.closest("input, textarea")) return;
    const { nativeEvent } = event;
    if (event.key === "Delete") editor.dispatchCommand(KEY_DELETE_COMMAND, nativeEvent);
    else if (event.ctrlKey || event.metaKey) editor.dispatchCommand(KEY_DOWN_COMMAND, nativeEvent);
  };
  const tabs = (
    <Tabs
      value={tab}
      onValueChange={(next) => {
        panel.value = next === "layers" ? "layers" : "format";
      }}
      className="flex min-h-0 flex-1 flex-col"
      onKeyDown={onKeyDown}
    >
      <div className="flex shrink-0 items-center justify-between border-b p-2">
        <TabsList>
          <TabsTrigger value="layers">{t("arrange.layers")}</TabsTrigger>
          <TabsTrigger value="format">{t("format")}</TabsTrigger>
        </TabsList>
        {docked ? (
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            aria-label={t("ui:close")}
            title={t("ui:close")}
            onClick={close}
          >
            <X />
          </Button>
        ) : null}
      </div>
      <TabsContent value="layers" className="mt-0 min-h-0 flex-1 overflow-y-auto p-2">
        <LayersTab paged={paged} />
      </TabsContent>
      <TabsContent value="format" className="mt-0 min-h-0 flex-1 overflow-y-auto p-3">
        <FormatTab altTextFocused={open === "altText"} />
      </TabsContent>
    </Tabs>
  );
  if (!docked) {
    return (
      <Sheet modal={false} open onOpenChange={(next) => !next && close()}>
        <SheetContent
          side="bottom"
          aria-describedby={undefined}
          className="flex h-[45dvh] flex-col gap-0 p-0"
          style={fileTheme ? themeVariables(fileTheme) : undefined}
          onOpenAutoFocus={(event) => open !== "altText" && event.preventDefault()}
          // It stays open while something is selected or moved on the page.
          onInteractOutside={(event) => event.preventDefault()}
        >
          <SheetTitle className="sr-only">
            {t(tab === "layers" ? "arrange.layers" : "format")}
          </SheetTitle>
          {tabs}
        </SheetContent>
      </Sheet>
    );
  }
  return (
    <aside
      ref={setElement}
      aria-label={t("arrange.panel")}
      className="w-72 shrink-0 border-l bg-background text-foreground"
    >
      <div
        className={cn("sticky flex flex-col", !height && "max-h-dvh")}
        style={{ top, height, ...(fileTheme ? themeVariables(fileTheme) : {}) }}
      >
        {tabs}
      </div>
    </aside>
  );
}
