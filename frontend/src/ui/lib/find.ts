/**
 * Where a query occurs in a piece of text, for find and replace.
 *
 * Matching is plain substring work rather than a pattern language: a query
 * is what the user typed, so a stray ``.`` or ``(`` must match itself.
 */

/**
 * ``text`` as it is compared — lower-cased a character at a time unless
 * case matters — with, for each unit of it, where in ``text`` its
 * character starts and ends. A letter's lower case can be longer than the
 * letter (Turkish ``İ`` lower-cases to two units), so a match found in the
 * compared text is cut out of the original by these, not by its own
 * indices.
 */
export const fold = (
  text: string,
  matchCase: boolean
): { folded: string; starts: number[]; ends: number[] } => {
  let folded = "";
  const starts: number[] = [];
  const ends: number[] = [];
  let at = 0;
  for (const ch of text) {
    // A final sigma is a sigma: lowercased alone, a capital one can't know
    // it ends a word.
    const compared = matchCase ? ch : ch.toLowerCase().replace("ς", "σ");
    folded += compared;
    for (let i = 0; i < compared.length; i++) {
      starts.push(at);
      ends.push(at + ch.length);
    }
    at += ch.length;
  }
  return { folded, starts, ends };
};

/** Where ``query`` occurs in ``text``, as ``[start, end)`` spans of
 *  ``text``, left to right and not overlapping. None for an empty query. */
export const occurrences = (
  text: string,
  query: string,
  matchCase: boolean
): [number, number][] => {
  const { folded, starts, ends } = fold(text, matchCase);
  const needle = fold(query, matchCase).folded;
  const spans: [number, number][] = [];
  for (let hit = folded.indexOf(needle); needle && hit >= 0; ) {
    const next = hit + needle.length;
    if (spans.length === 0 || starts[hit] >= spans[spans.length - 1][1])
      spans.push([starts[hit], ends[next - 1]]);
    hit = folded.indexOf(needle, next);
  }
  return spans;
};
