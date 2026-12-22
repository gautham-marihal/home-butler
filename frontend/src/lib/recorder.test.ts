import { describe, expect, it } from "vitest";

import { pickType } from "./recorder";

describe("recorder", () => {
  it("records in the first format the browser supports", () => {
    expect(pickType(() => true)).toBe("audio/webm;codecs=opus");
    expect(pickType((t) => t.startsWith("audio/mp4"))).toBe("audio/mp4"); // Safari
    expect(pickType(() => false)).toBe("");
  });
});
