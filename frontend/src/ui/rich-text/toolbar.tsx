import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { IS_APPLE } from "@lexical/utils";
import {
  $getSelection,
  $setSelection,
  type BaseSelection,
  COMMAND_PRIORITY_HIGH,
  FORMAT_TEXT_COMMAND,
  INDENT_CONTENT_COMMAND,
  KEY_DOWN_COMMAND,
  OUTDENT_CONTENT_COMMAND,
} from "lexical";
import {
  BoldIcon,
  ChevronDownIcon,
  CodeIcon,
  IndentDecreaseIcon,
  IndentIncreaseIcon,
  ItalicIcon,
  LinkIcon,
  ListIcon,
  ListOrderedIcon,
  ListTodoIcon,
  SquareCodeIcon,
  StrikethroughIcon,
  TableIcon,
  TextQuoteIcon,
  UnlinkIcon,
} from "lucide-react";
import {
  Fragment,
  type KeyboardEvent,
  type ReactNode,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { FieldContext } from "@/ui/field";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { useRovingFocus } from "@/ui/lib/rovingFocus";
import { BLOCKED_URL, sanitizeUrl } from "@/ui/lib/safeUrl";
import { cn } from "@/ui/lib/utils";
import { OverflowToolbar, type OverflowToolbarItem, ToolbarDivider } from "@/ui/overflow-toolbar";
import {
  $linkUrl,
  $marks,
  $removeLink,
  $setLink,
  $setTextStyle,
  $toggleCode,
  $toggleList,
  $toggleQuote,
  type ListKind,
  type Marks,
} from "@/ui/rich-text/extension";
import { MORE_FORMATS, type RichTextFormat } from "@/ui/rich-text/markdown";
import { usePictureTool } from "@/ui/rich-text/picture";
import type { RichTextTool } from "@/ui/rich-text/rich-text";
import { $selectedTable } from "@/ui/table-editing";
import { $tableEdits, TABLE_EDIT_GROUPS, TableSizeGrid } from "@/ui/table-menu";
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
  url: $linkUrl(),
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
    done(() => $setLink(url, typed.trim()));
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

const NONE: Marks = {
  bold: false,
  italic: false,
  strikethrough: false,
  code: false,
  quote: false,
  codeBlock: false,
  link: false,
  linked: false,
  table: false,
  style: "paragraph",
};

/** What can be done to the table the selection is in. */
function TableEdits() {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const edits = editor.read(() => {
    const selected = $selectedTable();
    return selected && $tableEdits(editor, selected);
  });
  if (!edits) return null;
  return Object.entries(TABLE_EDIT_GROUPS)
    .map(([group, ids]) => ({ group, ids: ids.filter((id) => edits[id].shown !== false) }))
    .filter(({ ids }) => ids.length > 0)
    .map(({ group, ids }, index) => (
      <Fragment key={group}>
        {index > 0 && <DropdownMenuSeparator />}
        {ids.map((id) => {
          const { Icon, count, run } = edits[id];
          return (
            <DropdownMenuItem key={id} onSelect={run}>
              <Icon aria-hidden />
              {t(`tableCommands.${id}`, { count })}
            </DropdownMenuItem>
          );
        })}
      </Fragment>
    ));
}

/**
 * The formats offered and the app's tools, as buttons: one Tab stop, the arrow
 * keys between them. Alt+F10 in the text goes to it, and Escape in it goes
 * back. With more than the usual formats, the row never wraps: what doesn't
 * fit is behind a button at its end.
 */
export function RichTextToolbar({
  formats,
  tools = [],
  disabled = false,
  trailing,
  onMenu,
}: {
  formats: ReadonlySet<RichTextFormat>;
  tools?: readonly RichTextTool[];
  disabled?: boolean;
  /** At the row's end, whatever fits in it. */
  trailing?: ReactNode;
  /** A menu of its own opened or closed, which takes focus out of the editor. */
  onMenu: (open: boolean) => void;
}) {
  const { t } = useTranslation(["editor", "ui"]);
  const [editor] = useLexicalComposerContext();
  const { props } = useRovingFocus<HTMLDivElement>();
  const bar = useRef<HTMLDivElement>(null);
  const [on, setOn] = useState(NONE);
  const [linking, setLinking] = useState<Linking | null>(null);
  const picture = usePictureTool();

  useEffect(() => {
    const read = () =>
      editor.read(() => {
        const now = $marks();
        if (!now) return;
        setOn((before) =>
          Object.entries(now).every(([name, value]) => before[name as keyof Marks] === value)
            ? before
            : now
        );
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
            bar.current?.querySelector<HTMLElement>('[tabindex="0"]')?.focus();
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
    [editor, links]
  );

  const change = (run: () => void) => editor.update(run);
  const setTextStyle = (next: string) => change(() => $setTextStyle(next as TextStyle));
  const toggle = (
    label: string,
    shortcut: string | null,
    icon: ReactNode,
    pressed: boolean,
    run: () => void,
    off = false
  ) => (
    <Toggle
      size="sm"
      pressed={pressed}
      disabled={disabled || off}
      aria-label={label}
      title={shortcut ? `${label} (${shortcut})` : label}
      // The text keeps the selection this is for.
      onMouseDown={(event) => event.preventDefault()}
      onClick={run}
    >
      {icon}
    </Toggle>
  );
  const press = (label: string, icon: ReactNode, run: () => void, shortcut?: string) => (
    <Button
      type="button"
      variant="ghost"
      size="icon-sm"
      disabled={disabled}
      aria-label={label}
      title={shortcut ? `${label} (${shortcut})` : label}
      onMouseDown={(event) => event.preventDefault()}
      onClick={run}
    >
      {icon}
    </Button>
  );
  const mark = (
    format: "bold" | "italic" | "strikethrough" | "code",
    label: string,
    shortcut: string,
    icon: ReactNode
  ): OverflowToolbarItem[] =>
    formats.has(format)
      ? [
          {
            id: format,
            node: toggle(label, shortcut, icon, on[format], () =>
              editor.dispatchCommand(FORMAT_TEXT_COMMAND, format)
            ),
          },
        ]
      : [];
  const list = (
    kind: ListKind,
    label: string,
    shortcut: string,
    icon: ReactNode
  ): OverflowToolbarItem => ({
    id: kind,
    startsGroup: kind === "bullet",
    node: toggle(
      label,
      shortcut,
      icon,
      on.style === kind,
      () => change(() => $toggleList(kind)),
      // A table's cell holds a line of words.
      on.table
    ),
  });
  const textStyle = on.style in TEXT_STYLES ? (on.style as TextStyle) : "paragraph";
  const backToText = (event: Event) => {
    event.preventDefault();
    editor.focus();
  };

  const textStyles = (
    <DropdownMenu onOpenChange={onMenu}>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          disabled={disabled || on.table}
          aria-label={`${t("textStyle")}: ${t(TEXT_STYLES[textStyle])}`}
        >
          {t(TEXT_STYLES[textStyle])}
          <ChevronDownIcon aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" onCloseAutoFocus={backToText}>
        <DropdownMenuRadioGroup value={textStyle} onValueChange={setTextStyle}>
          {Object.entries(TEXT_STYLES).map(([each, label]) => (
            <DropdownMenuRadioItem key={each} value={each}>
              {t(label)}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
  const table = (
    <DropdownMenu onOpenChange={onMenu}>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          disabled={disabled}
          className={cn(on.table && "bg-accent text-accent-foreground")}
          aria-label={t(on.table ? "tableActions" : "insertTable")}
          title={t(on.table ? "tableActions" : "insertTable")}
        >
          <TableIcon aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" onCloseAutoFocus={backToText}>
        {on.table ? <TableEdits /> : <TableSizeGrid editor={editor} />}
      </DropdownMenuContent>
    </DropdownMenu>
  );
  const unlink = press(t("richText.removeLink"), <UnlinkIcon aria-hidden />, () => {
    setLinking(null);
    change($removeLink);
    editor.focus();
  });
  const appTool = ({ label, icon: Icon, onSelect, choices }: RichTextTool) =>
    choices ? (
      <DropdownMenu onOpenChange={onMenu}>
        <DropdownMenuTrigger asChild>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            disabled={disabled}
            aria-label={label}
            title={label}
          >
            <Icon aria-hidden />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" onCloseAutoFocus={backToText}>
          {choices.map((choice) => (
            <DropdownMenuItem key={choice.id} onSelect={choice.onSelect}>
              <choice.icon aria-hidden />
              {choice.label}
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
    ) : (
      press(label, <Icon aria-hidden />, onSelect)
    );

  const nests = formats.has("nestedList") && on.style in { bullet: 1, number: 1, check: 1 };
  const items: OverflowToolbarItem[] = [
    ...(formats.has("heading") ? [{ id: "style", node: textStyles }] : []),
    ...mark("bold", t("bold"), key("B"), <BoldIcon aria-hidden />),
    ...mark("italic", t("italic"), key("I"), <ItalicIcon aria-hidden />),
    ...mark("strikethrough", t("strikethrough"), key("X", true), <StrikethroughIcon aria-hidden />),
    ...mark("code", t("richText.code"), key("E"), <CodeIcon aria-hidden />),
    ...(links
      ? [
          {
            id: "link",
            node: (
              <>
                {toggle(t("insertLink"), key("K"), <LinkIcon aria-hidden />, on.linked, () =>
                  setLinking(editor.read($linking))
                )}
                {on.link && unlink}
              </>
            ),
          },
        ]
      : []),
    ...(formats.has("list")
      ? [
          list("bullet", t("bulletedList"), key("8", true), <ListIcon aria-hidden />),
          list("number", t("numberedList"), key("7", true), <ListOrderedIcon aria-hidden />),
        ]
      : []),
    ...(formats.has("checklist")
      ? [list("check", t("checklist"), key("9", true), <ListTodoIcon aria-hidden />)]
      : []),
    ...(nests
      ? [
          {
            id: "outdent",
            node: press(
              t("outdent"),
              <IndentDecreaseIcon aria-hidden />,
              () => editor.dispatchCommand(OUTDENT_CONTENT_COMMAND, undefined),
              key("[")
            ),
          },
          {
            id: "indent",
            node: press(
              t("indent"),
              <IndentIncreaseIcon aria-hidden />,
              () => editor.dispatchCommand(INDENT_CONTENT_COMMAND, undefined),
              key("]")
            ),
          },
        ]
      : []),
    ...(formats.has("quote")
      ? [
          {
            id: "quote",
            startsGroup: true,
            node: toggle(t("blockQuote"), null, <TextQuoteIcon aria-hidden />, on.quote, () =>
              change($toggleQuote)
            ),
          },
        ]
      : []),
    ...(formats.has("codeBlock")
      ? [
          {
            id: "codeBlock",
            node: toggle(
              t("blockCode"),
              null,
              <SquareCodeIcon aria-hidden />,
              on.codeBlock,
              () => change($toggleCode),
              on.table
            ),
          },
        ]
      : []),
    ...(formats.has("table") ? [{ id: "table", node: table }] : []),
    ...[...tools, ...(picture.tool ? [picture.tool] : [])].map((tool, index) => ({
      id: tool.id,
      startsGroup: index === 0,
      node: appTool(tool),
    })),
  ];
  const sheds = tools.length > 0 || picture.tool || MORE_FORMATS.some((each) => formats.has(each));
  const toText = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "Escape" || !event.currentTarget.contains(event.target as Node)) return;
    event.preventDefault();
    editor.focus();
  };

  return (
    <>
      {sheds ? (
        <div ref={bar} className="flex items-center gap-1 border-b p-1" onKeyDown={toText}>
          <OverflowToolbar
            className="flex-1"
            items={items}
            label={t("format")}
            moreLabel={t("moreFormatting")}
            aria-keyshortcuts="Alt+F10"
            onPanel={onMenu}
          />
          {trailing}
        </div>
      ) : (
        <div ref={bar} className="flex items-center gap-1 border-b p-1" onKeyDown={toText}>
          <div
            role="toolbar"
            aria-label={t("format")}
            aria-keyshortcuts="Alt+F10"
            className="flex min-w-0 flex-1 flex-wrap items-center gap-1"
            {...props}
          >
            {items.map(({ id, node, startsGroup }, index) => (
              <Fragment key={id}>
                {index > 0 && (startsGroup || items[index - 1].id === "style") && (
                  <ToolbarDivider />
                )}
                {node}
              </Fragment>
            ))}
          </div>
          {trailing}
        </div>
      )}
      {picture.field}
      {linking && (
        <LinkForm key={linking.asked} linking={linking} onDone={() => setLinking(null)} />
      )}
    </>
  );
}
