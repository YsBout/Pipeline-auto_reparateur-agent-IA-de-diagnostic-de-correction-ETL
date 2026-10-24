// Lecture d'un diff unifié pour l'affichage : chaque ligne avec son genre.

export type DiffLine = {
  kind: "file" | "hunk" | "added" | "removed" | "context";
  text: string;
};

export function parseDiff(diff: string): DiffLine[] {
  return diff
    .replace(/\n$/, "")
    .split("\n")
    .map((text): DiffLine => {
      if (text.startsWith("+++") || text.startsWith("---")) return { kind: "file", text };
      if (text.startsWith("@@")) return { kind: "hunk", text };
      if (text.startsWith("+")) return { kind: "added", text };
      if (text.startsWith("-")) return { kind: "removed", text };
      return { kind: "context", text };
    });
}
