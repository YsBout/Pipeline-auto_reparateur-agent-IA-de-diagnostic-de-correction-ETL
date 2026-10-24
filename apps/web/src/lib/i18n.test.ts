import { describe, expect, it } from "vitest";

import { fixStatusLabel, LOCALES, pickLocale, riskLabel, statusLabel } from "./i18n";

describe("i18n", () => {
  it("l'anglais porte toutes les clés du français, et rien de plus", () => {
    expect(Object.keys(LOCALES.en).sort()).toEqual(Object.keys(LOCALES.fr).sort());
    for (const value of Object.values(LOCALES.en)) expect(value).not.toBe("");
  });

  it("choisit la langue du navigateur, le français par défaut", () => {
    expect(pickLocale(["en-US", "fr"])).toBe("en");
    expect(pickLocale(["de-DE"])).toBe("fr");
  });

  it("traduit les états et les niveaux de risque", () => {
    expect(statusLabel(LOCALES.fr, "awaiting_validation")).toBe("en validation");
    expect(statusLabel(LOCALES.en, "resolved")).toBe("resolved");
    expect(riskLabel(LOCALES.fr, "high")).toBe("élevé");
    expect(riskLabel(LOCALES.fr, null)).toBe("non évalué");
    expect(fixStatusLabel(LOCALES.fr, "rolled_back")).toBe("annulé");
  });
});
