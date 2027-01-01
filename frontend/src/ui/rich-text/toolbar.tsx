import { $createLinkNode, $toggleLink } from "@lexical/link";
import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { $createHeadingNode } from "@lexical/rich-text";
import { $setBlocksType } from "@lexical/selection";
import { IS_APPLE } from "@lexical/utils";
import {
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  $getSelection,
  $insertNodes,
  $isRangeSelection,
  $setSelection,
  type BaseSelection,
  COMMAND_PRIORITY_HIGH,
  FORMAT_TEXT_COMMAND,
  KEY_DOWN_COMMAND,
} from "lexical";
import {
  BoldIcon,
  ChevronDownIcon,
  ItalicIcon,
  LinkIcon,
  ListIcon,
  ListOrderedIcon,
  UnlinkIcon,
} from "lucide-react";
import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { FieldContext } from "@/ui/field";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { useRovingFocus } from "@/ui/lib/rovingFocus";
import { BLOCKED_URL, sanitizeUrl } from "@/ui/lib/safeUrl";
import { ToolbarDivider } from "@/ui/overflow-toolbar";
import { $blockStyle, $selectedLink, $toggleList, type BlockStyle } from "@/ui/rich-text/extension";
import { $unlink, type RichTextFormat } from "@/ui/rich-text/markdown";
import { Toggle } from "@/ui/toggle";

const TEXT_STYLES = {
  paragraph: "blockNormal",
  h1: "blockH1",
  h2: "blockH2",
  h3: "blockH3",
  h4: "blockH4",
  h5: "blockH5",
  h6: "blockH6",
} as const;
type TextStyle = keyof typeof TEXT_STYLES;

const key = (name: string, shift = false) =>
  IS_APPLE ? `${shift ? "⇧" : ""}⌘${name}` : `Ctrl+${shift ? "Shift+" : ""}${name}`;

const HOST = /^(?:localhost|[^\s:/?#@]+\.[^\s:/?#@.]+)(?::\d+)?(?:[/?#]|$)/i;

/** An address as it was typed, made one that goes somewhere: a bare host gets
 *  its scheme and an email address its own. Null for one a link can't go to. */
export const linkAddress = (typed: string): string | null => {
  const url = typed.trim();
  if (!url || /\s/.test(url)) return null;
  if (HOST.test(url)) return `https://${url}`;
  if (/^[^@/:]+@[^@/:]+\.[^@/:]+$/.test(url)) return `mailto:${url}`;
  // A scheme and more than it, or a place on this site.
  const whole = /^(?:[a-z][a-z0-9+.-]*:\/*[^/]|[/#?.])/i.test(url);
  return whole && sanitizeUrl(url) !== BLOCKED_URL ? url : null;
};

interface Linking {
  /** The address it goes to now; null for words that aren't a link yet. */
  url: string | null;
  selection: BaseSelection | null;
  /** Each asking has a form of its own. */
  asked: number;
}

let asked = 0;
const $linking = (): Linking => ({
  asked: ++asked,
  url: $selectedLink()?.getURL() ?? null,
  selection: $getSelection()?.clone() ?? null,
});

/** Where a link goes, asked under the toolbar. */
function LinkForm({ linking, onDone }: { linking: Linking; onDone: () => void }) {
  const { t } = useTranslation(["editor", "ui"]);
  const [editor] = useLexicalComposerContext();
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [typed, setTyped] = useState(linking.url ?? "");
  const [refused, setRefused] = useState(false);

  useEffect(() => input.current?.focus(), []);

  const done = (change?: () => void) => {
    editor.update(() => {
      $setSelection(linking.selection?.clone() ?? null);
      change?.();
    });
    onDone();
    editor.focus();
  };
  const save = () => {
    const url = typed === linking.url ? typed : linkAddress(typed);
    if (url === null) {
      setRefused(true);
      input.current?.focus();
      return;
    }
    done(() => {
      if (!$getSelection()) {
        // Nobody has been in the text yet: the link goes at its end.
        $getRoot().selectEnd();
        $selectedLink()?.selectNext(0, 0);
      }
      const link = $selectedLink();
      const selection = $getSelection();
      if (link) link.setURL(url);
      else if ($isRangeSelection(selection) && selection.isCollapsed()) {
        // No words to press yet: the address stands for them.
        $insertNodes([$createLinkNode(url).append($createTextNode(typed.trim()))]);
      } else $toggleLink(url, { rel: null });
    });
  };

  return (
    // Not the field around the editor, whose id and error are the text's.
    <FieldContext value={null}>
      <div className="space-y-1 border-b px-2 py-2">
        <Label htmlFor={id}>{t("richText.linkAddress")}</Label>
        <div className="flex flex-wrap items-center gap-2">
          <Input
            ref={input}
            id={id}
            inputMode="url"
            autoComplete="off"
            className="min-w-40 flex-1"
            value={typed}
            aria-invalid={refused || undefined}
            aria-describedby={refused ? `${id}-error` : undefined}
            onChange={(event) => {
              setTyped(event.target.value);
              setRefused(false);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                save();
              } else if (event.key === "Escape") {
                event.preventDefault();
                done();
              }
            }}
          />
          <Button type="button" size="sm" onClick={save}>
            {t(linking.url === null ? "richText.addLink" : "richText.saveLink")}
          </Button>
          <Button type="button" size="sm" variant="ghost" onClick={() => done()}>
            {t("ui:cancel")}
          </Button>
        </div>
        {refused && (
          <p id={`${id}-error`} role="alert" className="text-destructive text-xs">
            {t("richText.badAddress")}
          </p>
        )}
      </div>
    </FieldContext>
  );
}

/**
 * The formats offered, as buttons: one Tab stop, the arrow keys between them.
 * Alt+F10 in the text goes to it, and Escape in it goes back.
 */
export function RichTextToolbar({
  formats,
  onMenu,
}: {
  formats: ReadonlySet<RichTextFormat>;
  /** A menu of its own opened or closed, which takes focus out of the editor. */
  onMenu: (open: boolean) => void;
}) {
  const { t } = useTranslation(["editor", "ui"]);
  const [editor] = useLexicalComposerContext();
  const { root, props } = useRovingFocus<HTMLDivElement>();
  const [bold, setBold] = useState(false);
  const [italic, setItalic] = useState(false);
  const [style, setStyle] = useState<BlockStyle>("paragraph");
  const [linked, setLinked] = useState(false);
  const [linking, setLinking] = useState<Linking | null>(null);

  useEffect(() => {
    const read = () =>
      editor.read(() => {
        const selection = $getSelection();
        if (!$isRangeSelection(selection)) return;
        setBold(selection.hasFormat("bold"));
        setItalic(selection.hasFormat("italic"));
        setStyle($blockStyle());
        setLinked($selectedLink() !== null);
      });
    read();
    return editor.registerUpdateListener(read);
  }, [editor]);

  const links = formats.has("link");
  useEffect(
    () =>
      editor.registerCommand(
        KEY_DOWN_COMMAND,
        (event) => {
          if (event.altKey && event.key === "F10") {
            event.preventDefault();
            root?.querySelector<HTMLElement>('[tabindex="0"]')?.focus();
            return true;
          }
          const modifier = IS_APPLE ? event.metaKey : event.ctrlKey;
          if (!links || !modifier || event.altKey || event.shiftKey) return false;
          if (event.key.toLowerCase() !== "k") return false;
          event.preventDefault();
          setLinking($linking());
          return true;
        },
        COMMAND_PRIORITY_HIGH
      ),
    [editor, links, root]
  );

  const change = (run: () => void) => editor.update(run);
  const setTextStyle = (next: string) =>
    change(() =>
      $setBlocksType($getSelection(), () =>
        next === "paragraph"
          ? $createParagraphNode()
          : $createHeadingNode(next as Exclude<TextStyle, "paragraph">)
      )
    );
  const toggle = (
    label: string,
    shortcut: string,
    icon: ReactNode,
    pressed: boolean,
    run: () => void
  ) => (
    <Toggle
      size="sm"
      pressed={pressed}
      aria-label={label}
      title={`${label} (${shortcut})`}
      // The text keeps the selection this is for.
      onMouseDown={(event) => event.preventDefault()}
      onClick={run}
    >
      {icon}
    </Toggle>
  );
  const textStyle = style in TEXT_STYLES ? (style as TextStyle) : "paragraph";

  return (
    <>
      <div
        role="toolbar"
        aria-label={t("format")}
        aria-keyshortcuts="Alt+F10"
        className="flex flex-wrap items-center gap-1 border-b p-1"
        {...props}
        onKeyDown={(event) => {
          props.onKeyDown(event);
          if (event.key !== "Escape" || !event.currentTarget.contains(event.target as Node)) return;
          event.preventDefault();
          editor.focus();
        }}
      >
        {formats.has("heading") && (
          <>
            <DropdownMenu onOpenChange={onMenu}>
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  aria-label={`${t("textStyle")}: ${t(TEXT_STYLES[textStyle])}`}
                >
                  {t(TEXT_STYLES[textStyle])}
                  <ChevronDownIcon aria-hidden />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent
                align="start"
                onCloseAutoFocus={(event) => {
                  event.preventDefault();
                  editor.focus();
                }}
              >
                <DropdownMenuRadioGroup value={textStyle} onValueChange={setTextStyle}>
                  {Object.entries(TEXT_STYLES).map(([each, label]) => (
                    <DropdownMenuRadioItem key={each} value={each}>
                      {t(label)}
                    </DropdownMenuRadioItem>
                  ))}
                </DropdownMenuRadioGroup>
              </DropdownMenuContent>
            </DropdownMenu>
            <ToolbarDivider />
          </>
        )}
        {formats.has("bold") &&
          toggle(t("bold"), key("B"), <BoldIcon aria-hidden />, bold, () =>
            editor.dispatchCommand(FORMAT_TEXT_COMMAND, "bold")
          )}
        {formats.has("italic") &&
          toggle(t("italic"), key("I"), <ItalicIcon aria-hidden />, italic, () =>
            editor.dispatchCommand(FORMAT_TEXT_COMMAND, "italic")
          )}
        {links && (
          <>
            {toggle(t("insertLink"), key("K"), <LinkIcon aria-hidden />, linked, () =>
              setLinking(editor.read($linking))
            )}
            {linked && (
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label={t("richText.removeLink")}
                title={t("richText.removeLink")}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => {
                  setLinking(null);
                  change(() => {
                    const link = $selectedLink();
                    if (link) $unlink(link);
                  });
                  editor.focus();
                }}
              >
                <UnlinkIcon aria-hidden />
              </Button>
            )}
          </>
        )}
        {formats.has("list") && (
          <>
            <ToolbarDivider />
            {toggle(
              t("bulletedList"),
              key("8", true),
              <ListIcon aria-hidden />,
              style === "bullet",
              () => change(() => $toggleList("bullet"))
            )}
            {toggle(
              t("numberedList"),
              key("7", true),
              <ListOrderedIcon aria-hidden />,
              style === "number",
              () => change(() => $toggleList("number"))
            )}
          </>
        )}
      </div>
      {linking && (
        <LinkForm key={linking.asked} linking={linking} onDone={() => setLinking(null)} />
      )}
    </>
  );
}
