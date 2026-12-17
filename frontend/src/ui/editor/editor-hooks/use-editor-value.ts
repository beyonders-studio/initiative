import type { LexicalEditor } from "lexical";
import { useEffect, useEffectEvent, useState } from "react";

/**
 * What `$read` says of an editor's content or selection, kept up as they
 * change. The value is the same one until it reads as something else, so what
 * shows it is not drawn again on every key; it must be plain data.
 */
export function useEditorValue<T>(editor: LexicalEditor, $read: () => T): T {
  const [value, setValue] = useState(() => editor.read($read));
  const read = useEffectEvent($read);

  useEffect(() => {
    const update = () => {
      const next = editor.read(() => read());
      setValue((prev) => (JSON.stringify(prev) === JSON.stringify(next) ? prev : next));
    };
    update();
    return editor.registerUpdateListener(update);
  }, [editor]);

  return value;
}
