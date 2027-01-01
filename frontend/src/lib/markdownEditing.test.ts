import { expect, it } from "vitest";

import { imageMarkdown } from "./markdownEditing";

it("writes a picture with its file name as its alt text", () => {
  expect(imageMarkdown("screenshot.png", "/uploads/9/task-a.png")).toBe(
    "![screenshot](/uploads/9/task-a.png)"
  );
});

it("keeps the brackets its syntax is built from out of the alt text", () => {
  expect(imageMarkdown("plan [v2] (final).jpg", "/u")).toBe("![plan v2 final](/u)");
  expect(imageMarkdown(".png", "/u")).toBe("![image](/u)");
});
