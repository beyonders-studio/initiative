// A limit on a text's length counts characters, as the server does, and not the
// two halves JavaScript keeps an emoji in.

export const isLongerThan = (text: string, length: number): boolean =>
  text.length > length && (text.length > 2 * length || [...text].length > length);

/** The first ``length`` characters of ``text``. */
export const cutText = (text: string, length: number): string =>
  text.length <= length ? text : [...text.slice(0, 2 * length)].slice(0, length).join("");
