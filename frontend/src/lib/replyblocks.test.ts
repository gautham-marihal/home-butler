import { describe, expect, it } from "vitest";

import { replyBlocks } from "./replyblocks";

// Replies are test inputs

describe("replyBlocks", () => {
  it("keeps a short answer as one paragraph", () => {
    expect(replyBlocks("You have Milk. I picked Butter.")).toEqual([
      { kind: "p", lines: ["You have Milk. I picked Butter."] },
    ]);
  });

  it("turns Markdown lists into lists and drops bold markers", () => {
    const text = "For **pasta** you need:\n\n1. Penne\n2) Butter\n\n- Milk\n• Cheese\nThat's all.";
    expect(replyBlocks(text)).toEqual([
      { kind: "p", lines: ["For pasta you need:"] },
      { kind: "ol", lines: ["Penne", "Butter"] },
      { kind: "ul", lines: ["Milk", "Cheese"] },
      { kind: "p", lines: ["That's all."] },
    ]);
  });

  it("empty text has no blocks", () => {
    expect(replyBlocks("  \n ")).toEqual([]);
  });
});
