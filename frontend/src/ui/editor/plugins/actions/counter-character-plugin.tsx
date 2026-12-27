import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { $rootTextContent } from "@lexical/text";
import { useEffect, useState } from "react";

import { $bodyBlocks, $headersAndFooters } from "@/ui/editor/extensions/header-footer-extension";

let textEncoderInstance: null | TextEncoder = null;

function textEncoder(): null | TextEncoder {
  if (window.TextEncoder === undefined) {
    return null;
  }

  if (textEncoderInstance === null) {
    textEncoderInstance = new window.TextEncoder();
  }

  return textEncoderInstance;
}

function utf8Length(text: string) {
  const currentTextEncoder = textEncoder();

  if (currentTextEncoder === null) {
    // http://stackoverflow.com/a/5515960/210370
    const m = encodeURIComponent(text).match(/%[89ABab]/g);
    return text.length + (m ? m.length : 0);
  }

  return currentTextEncoder.encode(text).length;
}

interface CounterCharacterPluginProps {
  charset?: "UTF-8" | "UTF-16";
}

const strlen = (text: string, charset: "UTF-8" | "UTF-16") => {
  if (charset === "UTF-8") {
    return utf8Length(text);
  } else if (charset === "UTF-16") {
    return text.length;
  }
};

const countWords = (text: string) => {
  return text.split(/\s+/).filter((word) => word.length > 0).length;
};

/** The text's own words, its headers and footers left out. */
const $bodyText = (): string =>
  $headersAndFooters().length
    ? $bodyBlocks()
        .map((block) => block.getTextContent())
        .join("\n\n")
    : $rootTextContent();

export function CounterCharacterPlugin({ charset = "UTF-16" }: CounterCharacterPluginProps) {
  const [editor] = useLexicalComposerContext();
  const [stats, setStats] = useState(() => {
    const initialText = editor.getEditorState().read($bodyText);
    return {
      characters: strlen(initialText, charset),
      words: countWords(initialText),
    };
  });

  useEffect(() => {
    return editor.registerTextContentListener(() => {
      const currentText = editor.getEditorState().read($bodyText);
      setStats({
        characters: strlen(currentText, charset),
        words: countWords(currentText),
      });
    });
  }, [editor, charset]);

  return (
    <div className="flex gap-2 whitespace-nowrap text-gray-500 text-xs">
      <p>{stats.characters} characters</p>|<p>{stats.words} words</p>
    </div>
  );
}
