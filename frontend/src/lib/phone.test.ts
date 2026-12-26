import { describe, expect, it } from "vitest";

import { cleanPhone } from "./phone";

// Test inputs only: no real phone numbers
describe("cleanPhone", () => {
  it("accepts a mobile number written in the usual ways", () => {
    for (const typed of ["9000000001", "+91 90000 00001", "91 9000000001", "090000-00001", "(900) 0000001"]) {
      expect(cleanPhone(typed)).toBe("9000000001");
    }
  });

  it("refuses anything else", () => {
    for (const wrong of ["", "12345", "5000000001", "90000000011", "+1 9000000001", "phone"]) {
      expect(cleanPhone(wrong)).toBeNull();
    }
  });
});
