import { describe, expect, it } from "vitest";

import { agentWorking, railFromStatus, repairProgress } from "./progress";

const states = (steps: ReturnType<typeof repairProgress>) => steps.map((s) => s.state);

describe("avancement de la réparation", () => {
  it("suit l'agent étape par étape", () => {
    const open = { status: "open" };
    expect(states(repairProgress(open, null, []))).toEqual(["done", "current", "pending", "pending", "pending"]);
    expect(states(repairProgress(open, {}, []))).toEqual(["done", "done", "current", "pending", "pending"]);
    const proposed = [{ attempt: 1, status: "proposed" }];
    expect(states(repairProgress(open, {}, proposed))).toEqual(["done", "done", "done", "current", "pending"]);
    const tested = [{ attempt: 1, status: "tested" }];
    expect(states(repairProgress(open, {}, tested))).toEqual(["done", "done", "done", "done", "current"]);
    const submitted = [{ attempt: 2, status: "submitted" }, { attempt: 1, status: "test_failed" }];
    expect(states(repairProgress({ status: "awaiting_validation" }, {}, submitted))).toEqual([
      "done", "done", "done", "done", "done",
    ]);
  });

  it("signale une nouvelle tentative, puis l'escalade après la troisième", () => {
    const retry = [{ attempt: 1, status: "test_failed" }];
    expect(repairProgress({ status: "diagnosed" }, {}, retry)[3].state).toBe("current");
    const failed = [1, 2, 3].map((attempt) => ({ attempt, status: "test_failed" }));
    const steps = repairProgress({ status: "diagnosed" }, {}, failed);
    expect(steps[3].state).toBe("failed");
    expect(agentWorking({ status: "diagnosed" }, steps)).toBe(false);
  });

  it("marque l'étape en cours en échec quand le budget de l'incident est épuisé", () => {
    const escalated = { status: "diagnosed", escalated_at: "2026-10-25T10:00:00Z" };
    const steps = repairProgress(escalated, {}, []);
    expect(states(steps)).toEqual(["done", "done", "failed", "pending", "pending"]);
    expect(agentWorking(escalated, steps)).toBe(false);
  });

  it("s'arrête à la validation quand le correctif est rejeté, sans revenir au test", () => {
    const rejected = { status: "rejected" };
    const steps = repairProgress(rejected, {}, [{ attempt: 1, status: "rejected" }]);
    expect(states(steps)).toEqual(["done", "done", "done", "done", "failed"]);
    expect(agentWorking(rejected, steps)).toBe(false);
  });

  it("rafraîchit tant que l'agent travaille", () => {
    const open = { status: "open" };
    expect(agentWorking(open, repairProgress(open, null, []))).toBe(true);
    const tested = repairProgress(open, {}, [{ attempt: 1, status: "tested" }]);
    expect(agentWorking(open, tested)).toBe(false);
    expect(agentWorking({ status: "resolved" }, repairProgress({ status: "resolved" }, {}, []))).toBe(false);
  });
});

describe("railFromStatus", () => {
  const states = (status: string, escalated_at: string | null = null) =>
    railFromStatus({ status, escalated_at }).map((s) => s.state);

  it("suit le statut de l'incident, étape par étape", () => {
    expect(states("open")).toEqual(["done", "current", "pending", "pending", "pending"]);
    expect(states("awaiting_validation")).toEqual(["done", "done", "done", "done", "current"]);
    expect(states("resolved")).toEqual(["done", "done", "done", "done", "done"]);
  });

  it("marque l'arrêt : correctif rejeté ou incident confié à un humain", () => {
    expect(states("rejected")).toEqual(["done", "done", "done", "done", "failed"]);
    expect(states("diagnosed", "2026-11-19T10:00:00Z")).toEqual(["done", "done", "failed", "pending", "pending"]);
  });
});
