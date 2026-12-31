/** Whether the browser's own email field would take `text` as an address. */
const isEmail = (text: string) => {
  const input = document.createElement("input");
  input.type = "email";
  input.required = true;
  input.value = text;
  return input.checkValidity();
};

/**
 * The addresses in a pasted list, each once: separated by commas, semicolons,
 * spaces or lines, and with or without a name ("Ada L <ada@example.com>").
 * `invalid` is what was pasted that is no address.
 */
export const parseEmailList = (text: string): { emails: string[]; invalid: string[] } => {
  const entries = text.split(/[\n,;]/).flatMap((part) => {
    const open = part.lastIndexOf("<");
    const close = part.indexOf(">", open);
    return open >= 0 && close > open ? [part.slice(open + 1, close).trim()] : part.split(/\s+/);
  });
  const found = new Map(entries.filter(Boolean).map((entry) => [entry.toLowerCase(), entry]));
  const unique = [...found.values()];
  return { emails: unique.filter(isEmail), invalid: unique.filter((entry) => !isEmail(entry)) };
};
