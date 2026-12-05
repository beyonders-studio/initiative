import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { FactsNode } from "./FactsNode";

describe("FactsNode", () => {
  it("names a list before a badge for each of its values, and tones a badge by its value", () => {
    render(
      <FactsNode
        node={{
          kind: "facts",
          badges: [
            { label: "Priority", value: { value: "Urgent", tone: "negative" } },
            { label: "Required skills", value: ["Arcana", "History"] },
          ],
        }}
      />
    );

    const [priority, skills] = screen.getAllByRole("listitem");
    expect(priority).toHaveTextContent("Priority: Urgent");
    expect(skills).toHaveTextContent("Required skills");
    expect(screen.getByText("Arcana")).toBeInTheDocument();
    expect(screen.getByText("History")).toBeInTheDocument();
    expect(screen.getByText("Priority: Urgent").className).toContain("destructive");
  });
});
