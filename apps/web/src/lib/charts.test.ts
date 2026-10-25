import { describe, expect, it } from "vitest";

import { formatDuration, niceMax, timeAgo, trend } from "./charts";

const UNITS = { minutes: "min", hours: "h", days: "j" };

describe("tableau de bord", () => {
  it("arrondit le haut de l'échelle à une valeur ronde", () => {
    expect([0, 1, 3, 7, 12, 48, 230, 1000].map(niceMax)).toEqual([0, 1, 3, 10, 20, 50, 500, 1000]);
  });

  it("compare à la période précédente", () => {
    expect(trend(0.8, 0.7)).toEqual({ direction: "up", delta: expect.closeTo(0.1) });
    expect(trend(3, 5)).toEqual({ direction: "down", delta: -2 });
    expect(trend(2, 2)).toEqual({ direction: "flat", delta: 0 });
    expect(trend(null, 2)).toBeNull();
  });

  it("écrit une durée à l'unité la plus parlante", () => {
    expect(formatDuration(42.4, UNITS)).toBe("42 min");
    expect(formatDuration(200, UNITS)).toBe("3 h 20");
    expect(formatDuration(120, UNITS)).toBe("2 h");
    expect(formatDuration(60 * 52, UNITS)).toBe("2 j 4 h");
    expect(formatDuration(null, UNITS)).toBeNull();
  });

  it("donne le temps écoulé dans la langue choisie", () => {
    const now = new Date("2026-10-25T12:00:00Z");
    expect(timeAgo("2026-10-25T11:55:00Z", "fr-FR", now)).toBe("il y a 5 minutes");
    expect(timeAgo("2026-10-24T12:00:00Z", "en-GB", now)).toBe("yesterday");
  });
});
