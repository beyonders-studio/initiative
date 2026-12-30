import {
  $getNodeByKey,
  $getRoot,
  $getSelection,
  $isElementNode,
  $isRangeSelection,
  $isTextNode,
  $setSelection,
  COMMAND_PRIORITY_LOW,
  KEY_ESCAPE_COMMAND,
  type LexicalEditor,
  type RangeSelection,
} from "lexical";
import { useEffect, useEffectEvent, useRef, useState } from "react";

import { useEditorValue } from "@/ui/editor/editor-hooks/use-editor-value";
import {
  $bodyBlocks,
  $ensureHeaderFooter,
  $getHeaderFooterSetup,
  $isHeaderFooterNode,
  $selectedHeaderFooter,
  type HeaderFooterNode,
  type HeaderFooterPart,
  type HeaderFooterType,
  headerFooterOn,
} from "@/ui/editor/extensions/header-footer-extension";
import { $getPageSetup, $setPage } from "@/ui/editor/extensions/page-setup-extension";
import { type Laid, pageAt } from "@/ui/editor/page-flow";
import type { PageView } from "@/ui/editor/page-view";

/** The header or footer being written in, on the page it is written on. */
export interface EditedPart {
  key: string;
  part: HeaderFooterPart;
  pages: HeaderFooterType;
  page: number;
}

export interface HeaderFooterEditing {
  /** Whether they can be written in here. */
  enabled: boolean;
  edited: EditedPart | null;
  /** Write in a page's header or footer, made where it has none: the page
   *  at `page`, or the one the caret is on. `$write` fills it in first. */
  open: (
    part: HeaderFooterPart,
    options?: { page?: number; $write?: (node: HeaderFooterNode) => void }
  ) => void;
  close: () => void;
  /** Write in the text with its pages shown, for what only they can say. */
  onPages: ($write: () => void) => void;
  /** The page the caret is on, or the one at the top of what is seen. */
  caretPage: () => number;
}

/** Put the caret back where it was in the text, or at its start. */
function $returnTo(before: RangeSelection | null) {
  const stands = ({ key, offset }: RangeSelection["anchor"]) => {
    const node = $getNodeByKey(key);
    const size = $isElementNode(node) ? node.getChildrenSize() : node?.getTextContentSize();
    return size !== undefined && offset <= size;
  };
  if (before && stands(before.anchor) && stands(before.focus)) {
    $setSelection(before.clone());
    return;
  }
  const [first] = $bodyBlocks();
  if ($isElementNode(first)) first.selectStart();
  else {
    const at = first?.getIndexWithinParent() ?? 0;
    $getRoot().select(at, at);
  }
}

/**
 * Writing in a document's headers and footers. The caret in one is what opens
 * it, so it closes as the caret goes back to the text; each is written on one
 * of the pages it is for, the others showing it as it changes.
 */
export function useHeaderFooter(
  editor: LexicalEditor,
  view: PageView,
  { pages }: Laid,
  writable: boolean
): HeaderFooterEditing {
  const onPage = view.layout === "page";
  const enabled = writable && !view.source;
  const [at, setAt] = useState(0);
  const before = useRef<RangeSelection | null>(null);
  const now = useEditorValue(editor, () => {
    const node = $selectedHeaderFooter();
    return node && { key: node.getKey(), part: node.getPart(), pages: node.getPages() };
  });

  const setup = useEditorValue(editor, $getHeaderFooterSetup);

  const close = () => editor.update(() => $returnTo(before.current));

  const shows = (page: number) => headerFooterOn(page, setup) === now?.pages;
  const first = shows(at) ? at : pages.findIndex((_, page) => shows(page));

  // Where it cannot be written in, or no page shows it, the caret is not in it.
  const left = now !== null && !(enabled && onPage && (first >= 0 || !pages.length));
  const leave = useEffectEvent(close);
  useEffect(() => {
    if (left) leave();
  }, [left]);

  const edited = now !== null && !left ? now : null;
  const page = Math.max(0, first);

  const key = edited?.key;
  useEffect(() => {
    const element = key ? editor.getElementByKey(key) : null;
    if (!element) return;
    element.scrollIntoView({ block: "nearest" });
    const unregister = editor.registerCommand(
      KEY_ESCAPE_COMMAND,
      () => {
        leave();
        return true;
      },
      COMMAND_PRIORITY_LOW
    );
    return () => {
      unregister();
    };
  }, [editor, key]);

  /** The page the caret is on, or, where that is out of sight, the one at the
   *  top of what is seen. */
  const caretPage = () => {
    const root = editor.getRootElement();
    const caret = editor.read(() => {
      const selection = $getSelection();
      return $isRangeSelection(selection) && editor.getElementByKey(selection.focus.key);
    });
    if (!root) return 0;
    let scroller = root.parentElement;
    while (scroller && getComputedStyle(scroller).overflowY !== "auto") {
      scroller = scroller.parentElement;
    }
    const seen = scroller?.getBoundingClientRect();
    const top = Math.max(0, seen?.top ?? 0);
    const bottom = Math.min(window.innerHeight, seen?.bottom ?? window.innerHeight);
    const y = caret ? caret.getBoundingClientRect().top : top;
    const from = root.getBoundingClientRect().top;
    return pageAt(pages, ((y >= top && y <= bottom ? y : top) - from) / view.scale);
  };

  const $sizePages = () => {
    if (!$getPageSetup().size) $setPage({}, view.paper);
  };

  return {
    enabled,
    edited: edited && { ...edited, page },
    open: (part, { page: asked, $write } = {}) => {
      const target = asked ?? (edited ? page : onPage ? caretPage() : 0);
      setAt(target);
      if (!onPage) view.setLayout("page");
      let key = "";
      const $open = () => {
        const selection = $getSelection();
        if (!$selectedHeaderFooter()) {
          before.current = $isRangeSelection(selection) ? selection.clone() : null;
        }
        // One drawn on pages keeps the page it is drawn on.
        $sizePages();
        const node = $ensureHeaderFooter(part, headerFooterOn(target, $getHeaderFooterSetup()));
        $write?.(node);
        key = node.getKey();
      };
      // Shown first: a browser puts no caret in what it does not show.
      editor.update($open, {
        onUpdate: () => {
          const element = editor.getElementByKey(key);
          if (element) element.dataset.editing = "";
          editor.update(() => {
            const node = $getNodeByKey(key);
            if (!$isHeaderFooterNode(node)) return;
            const selection = node.selectEnd();
            // What is typed next looks as what it follows does.
            const last = node.getLastDescendant();
            if ($isTextNode(last)) {
              selection.setFormat(last.getFormat());
              selection.setStyle(last.getStyle());
            }
          });
        },
      });
    },
    close,
    caretPage,
    onPages: ($write) => {
      if (!onPage) view.setLayout("page");
      editor.update(() => {
        $sizePages();
        $write();
      });
    },
  };
}
