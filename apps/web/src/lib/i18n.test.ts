import { describe, expect, it } from "vitest";

import { agentStepLabel, fixStatusLabel, LOCALES, noPullRequestReason, pickLocale, riskLabel, statusLabel } from "./i18n";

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

  it("nomme l'étape de l'agent en panne, tentative comprise", () => {
    expect(agentStepLabel(LOCALES.fr, "tester-2")).toBe("Tester en sandbox (tentative 2 sur 3)");
    expect(agentStepLabel(LOCALES.fr, "chercher-en-memoire")).toBe("Chercher en mémoire");
    expect(agentStepLabel(LOCALES.en, "inconnue")).toBe("inconnue");
  });

  it("explique l'absence de Pull Request selon sa cause", () => {
    expect(noPullRequestReason(LOCALES.fr, "local_repository")).toContain("dossier local");
    expect(noPullRequestReason(LOCALES.fr, null)).toBe(LOCALES.fr.noPullRequestHelp);
  });
});
