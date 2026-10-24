import { describe, expect, it } from "vitest";

import { parseDiff } from "./diff";

describe("parseDiff", () => {
  it("classe chaque ligne d'un diff unifié", () => {
    const diff = "--- a/m.sql\n+++ b/m.sql\n@@ -1,2 +1,2 @@\n select\n-    amount_eur\n+    amount as amount_eur\n";
    expect(parseDiff(diff).map((line) => line.kind)).toEqual([
      "file", "file", "hunk", "context", "removed", "added",
    ]);
  });
});
