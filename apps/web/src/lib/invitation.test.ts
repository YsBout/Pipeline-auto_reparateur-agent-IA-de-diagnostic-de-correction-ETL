import { describe, expect, it } from "vitest";

import { invitationFromHash } from "./invitation";

describe("invitationFromHash", () => {
  it("lit le jeton dans le fragment du lien", () => {
    expect(invitationFromHash("#token=abc%2Bdef")).toBe("abc+def");
    expect(invitationFromHash("")).toBeNull();
  });
});
