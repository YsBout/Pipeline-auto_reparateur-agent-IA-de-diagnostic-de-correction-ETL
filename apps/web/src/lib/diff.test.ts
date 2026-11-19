import { describe, expect, it } from "vitest";

import { diffFiles, parseDiff } from "./diff";

const DIFF = "--- a/m.sql\n+++ b/m.sql\n@@ -3,3 +3,3 @@\n select\n-    amount_eur\n+    amount as amount_eur\n from x\n";

describe("parseDiff", () => {
  it("classe chaque ligne d'un diff unifié", () => {
    expect(parseDiff(DIFF).map((line) => line.kind)).toEqual([
      "file", "file", "hunk", "context", "removed", "added", "context",
    ]);
  });

  it("numérote les lignes avant et après le correctif", () => {
    const lines = parseDiff(DIFF).filter((line) => line.kind !== "file" && line.kind !== "hunk");
    expect(lines.map((line) => [line.oldLine, line.newLine])).toEqual([
      [3, 3], [4, undefined], [undefined, 4], [5, 5],
    ]);
  });

  it("donne le fichier modifié", () => {
    expect(diffFiles(parseDiff(DIFF))).toEqual(["m.sql"]);
  });
});
