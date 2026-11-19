// Lecture d'un diff unifié pour l'affichage : chaque ligne avec son genre et ses numéros de
// ligne, avant et après le correctif (comme dans une relecture de code).

export type DiffLine = {
  kind: "file" | "hunk" | "added" | "removed" | "context";
  text: string;
  oldLine?: number;
  newLine?: number;
};

const HUNK = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/;

export function parseDiff(diff: string): DiffLine[] {
  let oldLine = 0;
  let newLine = 0;
  return diff
    .replace(/\n$/, "")
    .split("\n")
    .map((text): DiffLine => {
      if (text.startsWith("+++") || text.startsWith("---")) return { kind: "file", text };
      if (text.startsWith("@@")) {
        const match = HUNK.exec(text);
        if (match) {
          oldLine = Number(match[1]);
          newLine = Number(match[2]);
        }
        return { kind: "hunk", text };
      }
      if (text.startsWith("+")) return { kind: "added", text, newLine: newLine++ };
      if (text.startsWith("-")) return { kind: "removed", text, oldLine: oldLine++ };
      return { kind: "context", text, oldLine: oldLine++, newLine: newLine++ };
    });
}

// Fichier modifié, tiré de l'en-tête « +++ b/… » (ou « --- a/… » pour une suppression).
export function diffFiles(lines: DiffLine[]): string[] {
  return lines
    .filter((line) => line.kind === "file" && line.text.startsWith("+++"))
    .map((line) => line.text.replace(/^\+\+\+ (b\/)?/, ""))
    .filter((path) => path !== "/dev/null");
}
