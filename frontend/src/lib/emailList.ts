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
  const entries = text
    // A quoted name may hold a comma: "Doe, Ada" <ada@example.com>.
    .replace(/"[^"]*"(?=\s*<)/g, " ")
    .split(/[\n,;]|(?<=>)/)
    .flatMap((part) => {
      const open = part.indexOf("<");
      if (open < 0 || !part.endsWith(">")) return part.split(/\s+/);
      // The words before the bracket are a name, unless one is an address too.
      const before = part.slice(0, open).split(/\s+/);
      return [
        ...before.filter((word) => word.includes("@")),
        part.slice(open + 1, -1).trim() || part.trim(),
      ];
    });
  const found = new Map(entries.filter(Boolean).map((entry) => [entry.toLowerCase(), entry]));
  const unique = [...found.values()];
  return { emails: unique.filter(isEmail), invalid: unique.filter((entry) => !isEmail(entry)) };
};
