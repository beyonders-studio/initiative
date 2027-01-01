/**
 * A stored picture, written as markdown. The alt text is the file's name
 * without its extension — what a screen reader says, and what shows if the
 * picture cannot load — with the characters the syntax is built from taken out.
 */
export const imageMarkdown = (fileName: string, url: string): string => {
  const alt = fileName.replace(/\.[^.]+$/, "").replace(/[[\]()]/g, "") || "image";
  return `![${alt}](${url})`;
};
