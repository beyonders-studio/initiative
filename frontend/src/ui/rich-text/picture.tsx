import type { TextMatchTransformer } from "@lexical/markdown";
import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { useLexicalNodeSelection } from "@lexical/react/useLexicalNodeSelection";
import { DRAG_DROP_PASTE } from "@lexical/rich-text";
import {
  $create,
  $createLineBreakNode,
  $createNodeSelection,
  $getNodeByKey,
  $getRoot,
  $getSelection,
  $getState,
  $insertNodes,
  $isNodeSelection,
  $isRangeSelection,
  $setSelection,
  $setState,
  COMMAND_PRIORITY_LOW,
  createState,
  DecoratorNode,
  defineExtension,
  HISTORY_MERGE_TAG,
  type LexicalEditor,
  type NodeKey,
} from "lexical";
import { CameraIcon, ImageIcon, ImagePlusIcon, ImagesIcon, UploadIcon } from "lucide-react";
import {
  createContext,
  type ReactNode,
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import { FieldContext } from "@/ui/field";
import { host } from "@/ui/host";
import { usePhotoCapture } from "@/ui/image-picker";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { cn } from "@/ui/lib/utils";
import { $replaceInSource } from "@/ui/markdown/source";
import type { RichTextChoice, RichTextPictures, RichTextTool } from "@/ui/rich-text/rich-text";
import { $markdownNode } from "@/ui/rich-text/source";

export const PicturesContext = createContext<RichTextPictures | undefined>(undefined);

const text = { parse: (value: unknown) => (typeof value === "string" ? value : "") };
const srcState = createState("src", text);
const altState = createState("alt", text);
const titleState = createState("title", text);

/** What a picture's address is until it is kept, and the address it was kept
 *  at: undoing may bring back one from before. */
const UPLOADING = "uploading:";
const kept = new Map<string, string>();
const addressOf = (src: string) => kept.get(src) ?? src;
let uploads = 0;

/** The words of each picture on its way, and how the Markdown view shows its
 *  place until it is there. */
const coming = new Map<string, string>();
const PLACE = /!\[(?:\\.|[^\]\\])*\]\((uploading:\d+)\)/g;

/** What the Markdown view's text says of its pictures: nothing of one on its
 *  way, and where one is that has been kept. */
export const withPictures = (shown: string) =>
  shown.replace(PLACE, (written, uploading: string) => {
    const alt = coming.get(uploading);
    if (alt === undefined) return written;
    const address = kept.get(uploading);
    return address ? pictureMarkdown(address, alt) : "";
  });

class PictureNode extends DecoratorNode<ReactNode> {
  $config() {
    return this.config("rich-text-picture", {
      extends: DecoratorNode,
      stateConfigs: [srcState, altState, titleState].map((stateConfig) => ({
        flat: true,
        stateConfig,
      })),
    });
  }
  createDOM() {
    return document.createElement("span");
  }
  updateDOM() {
    return false;
  }
  isInline() {
    return true;
  }
  getTextContent() {
    return $getState(this, altState) || addressOf($getState(this, srcState));
  }
  decorate() {
    return (
      <Picture
        nodeKey={this.getKey()}
        src={$getState(this, srcState)}
        alt={$getState(this, altState)}
      />
    );
  }
}

const $createPicture = (src: string, alt: string, title = "") => {
  const node = $create(PictureNode);
  $setState(node, srcState, src);
  $setState(node, altState, alt);
  $setState(node, titleState, title);
  return node;
};

export const pictureExtension = defineExtension({
  name: "@initiative/rich-text/picture",
  nodes: () => [PictureNode],
});

const PICTURE =
  /!\[((?:\\.|[^\]\\])*)\]\([ \t]*(<[^<>\n]*>|(?:\\.|[^\s()\\]|\([^\s()]*\))+)(?:\s+("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'))?[ \t]*\)/;
const unescaped = (written: string) => written.replace(/\\([!-/:-@[-`{-~])/g, "$1");

const pictureMarkdown = (src: string, alt: string, title = "") => {
  const words = alt.replace(/[\\[\]*_`~<&]/g, "\\$&");
  const about = title && ` "${title.replace(/[\\"]/g, "\\$&")}"`;
  const address = /[\s()\\<>]/.test(src) ? `<${src.replace(/[\\<>]/g, "\\$&")}>` : src;
  return `![${words}](${address}${about})`;
};

/** How a picture is written. One whose address isn't safe stays as it is. */
export const pictureTransformer = (safe: (url: string) => boolean): TextMatchTransformer => ({
  type: "text-match",
  dependencies: [PictureNode],
  importRegExp: PICTURE,
  regExp: new RegExp(`${PICTURE.source}$`),
  trigger: ")",
  replace: (node, [, alt, address, title = ""]) => {
    const src = unescaped(address.replace(/^<|>$/g, ""));
    if (!safe(src)) return;
    node.replace(
      $createPicture(src, unescaped(alt).replace(/\s+/g, " "), unescaped(title.slice(1, -1)))
    );
  },
  export: (node) => {
    if (!(node instanceof PictureNode)) return null;
    const src = addressOf($getState(node, srcState));
    // Not until there is a picture.
    if (src.startsWith(UPLOADING)) return "";
    return pictureMarkdown(src, $getState(node, altState), $getState(node, titleState));
  },
});

/** Put pictures in where the caret is, each on a line of its own, and keep
 *  them: the picture is there at once, and goes again if it can't be kept. In
 *  the Markdown view, `waiting` says so in its place. */
const addPictures = (
  editor: LexicalEditor,
  files: readonly File[],
  { upload }: RichTextPictures,
  waiting: (name: string) => string,
  failed: (error: unknown) => void
) => {
  if (!upload || !editor.isEditable()) return;
  for (const [index, file] of files.entries()) {
    const uploading = `${UPLOADING}${++uploads}`;
    const alt = file.name.replace(/\.[^.]+$/, "");
    const place = `![${waiting(alt).replace(/[\\[\]]/g, "\\$&")}](${uploading})`;
    coming.set(uploading, alt);
    let key: NodeKey;
    editor.update(() => {
      if (!$getSelection()) $getRoot().selectEnd();
      if ($markdownNode()) {
        $getSelection()?.insertRawText(index ? `\n${place}` : place);
        return;
      }
      const picture = $createPicture(uploading, alt);
      key = picture.getKey();
      const selection = $getSelection();
      const starts =
        $isRangeSelection(selection) &&
        selection.anchor.offset === 0 &&
        (selection.anchor.type === "element" || !selection.anchor.getNode().getPreviousSibling());
      $insertNodes(starts ? [picture] : [$createLineBreakNode(), picture]);
    });
    const settle = (change: (node: PictureNode) => void) =>
      editor.update(
        () => {
          const source = $markdownNode();
          if (source) {
            const at = source.getTextContent().indexOf(place);
            if (at >= 0) $replaceInSource(source, at, at + place.length, withPictures(place));
            return;
          }
          const node = $getNodeByKey(key);
          if (node instanceof PictureNode) change(node);
        },
        { tag: HISTORY_MERGE_TAG }
      );
    upload(file).then(
      (address) => {
        kept.set(uploading, address);
        settle((node) => $setState(node, srcState, address));
      },
      (error: unknown) => {
        settle((node) => node.remove());
        failed(error);
      }
    );
  }
};

/** Adds pictures to the editor, saying so where one can't be kept. */
const useAddPictures = () => {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const pictures = useContext(PicturesContext);
  return (files: readonly File[]) => {
    if (!pictures) return;
    addPictures(
      editor,
      files,
      pictures,
      (name) => t("richText.uploadingPicture", { name }),
      (error) => host.toast.error(pictures.failed?.(error) ?? t("pictureNotAdded"))
    );
  };
};

/** The toolbar's picture button, and the file field it opens. */
export const usePictureTool = (): { tool: RichTextTool | null; field: ReactNode } => {
  const { t } = useTranslation(["editor", "ui"]);
  const pictures = useContext(PicturesContext);
  const add = useAddPictures();
  const input = useRef<HTMLInputElement>(null);
  const { capture } = usePhotoCapture((file) => add([file]));
  if (!pictures?.upload) return { tool: null, field: null };

  const choose = () => input.current?.click();
  const own: RichTextChoice[] = host.camera
    ? [
        {
          id: "camera",
          label: t("ui:imagePicker.takePhoto"),
          icon: CameraIcon,
          onSelect: () => void capture("camera"),
        },
        {
          id: "library",
          label: t("ui:imagePicker.chooseFromLibrary"),
          icon: ImagesIcon,
          onSelect: () => void capture("library"),
        },
      ]
    : [{ id: "upload", label: t("richText.uploadPicture"), icon: UploadIcon, onSelect: choose }];
  const choices = [...own, ...(pictures.choices ?? [])];
  return {
    tool: {
      id: "picture",
      label: t("image"),
      icon: ImagePlusIcon,
      onSelect: choose,
      choices: choices.length > 1 ? choices : undefined,
    },
    field: (
      <input
        ref={input}
        type="file"
        accept="image/*"
        multiple
        hidden
        tabIndex={-1}
        aria-hidden
        onChange={(event) => {
          const files = Array.from(event.target.files ?? []);
          // Cleared, so the same picture chosen twice still comes here.
          event.target.value = "";
          add(files);
        }}
      />
    ),
  };
};

/** One picture in the text. A press picks it, for its words or to delete it. */
function Picture({ nodeKey, src, alt }: { nodeKey: NodeKey; src: string; alt: string }) {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const [selected] = useLexicalNodeSelection(nodeKey);
  const pictures = useContext(PicturesContext);
  const address = addressOf(src);
  if (address.startsWith(UPLOADING)) {
    return (
      <span role="status" className="text-muted-foreground italic">
        {t("richText.uploadingPicture", { name: alt })}
      </span>
    );
  }
  const shown = pictures?.show(address) ?? null;
  const ring = selected && editor.isEditable() && "ring-2 ring-ring ring-offset-1";
  const pick = () => {
    if (!editor.isEditable()) return;
    editor.update(() => {
      const selection = $createNodeSelection();
      selection.add(nodeKey);
      $setSelection(selection);
    });
  };
  return shown === null ? (
    // Nothing is fetched from where the app doesn't say to: its name stands for it.
    <span
      onClick={pick}
      className={cn("rounded bg-muted px-1 text-muted-foreground [&_svg]:inline", ring)}
    >
      <ImageIcon aria-hidden className="size-4" /> {alt || address}
    </span>
  ) : (
    <img
      src={shown}
      alt={alt}
      draggable={false}
      onClick={pick}
      className={cn("inline-block max-h-80 max-w-full rounded-md border", ring)}
    />
  );
}

/** Pictures pasted and dropped, and the words for the one picked. */
export function Pictures() {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const id = useId();
  const add = useAddPictures();
  const latest = useRef(add);
  latest.current = add;
  const [picked, setPicked] = useState<{ key: NodeKey; alt: string } | null>(null);

  useEffect(
    () =>
      editor.registerCommand(
        DRAG_DROP_PASTE,
        (files) => {
          const pictures = files.filter((file) => file.type.startsWith("image/"));
          latest.current(pictures);
          return pictures.length > 0;
        },
        COMMAND_PRIORITY_LOW
      ),
    [editor]
  );
  useEffect(
    () =>
      editor.registerUpdateListener(({ editorState }) =>
        editorState.read(() => {
          const selection = $getSelection();
          const nodes = $isNodeSelection(selection) ? selection.getNodes() : [];
          const node = nodes.length === 1 ? nodes[0] : null;
          const now =
            node instanceof PictureNode &&
            !addressOf($getState(node, srcState)).startsWith(UPLOADING)
              ? { key: node.getKey(), alt: $getState(node, altState) }
              : null;
          setPicked((before) =>
            before?.key === now?.key && before?.alt === now?.alt ? before : now
          );
        })
      ),
    [editor]
  );

  if (!picked || !editor.isEditable()) return null;
  return (
    // Not the field around the editor, whose id and error are the text's.
    <FieldContext value={null}>
      <div className="space-y-1 border-t px-2 py-2">
        <Label htmlFor={id}>{t("imageDialog.altText")}</Label>
        <Input
          id={id}
          value={picked.alt}
          placeholder={t("imageDialog.altTextPlaceholder")}
          onChange={(event) => {
            const alt = event.target.value;
            editor.update(
              () => {
                const node = $getNodeByKey(picked.key);
                if (node) $setState(node, altState, alt);
              },
              { discrete: true }
            );
          }}
          onKeyDown={(event) => {
            if (event.key !== "Enter" && event.key !== "Escape") return;
            event.preventDefault();
            editor.update(() => {
              $getNodeByKey(picked.key)?.selectNext();
            });
            editor.focus();
          }}
        />
      </div>
    </FieldContext>
  );
}
