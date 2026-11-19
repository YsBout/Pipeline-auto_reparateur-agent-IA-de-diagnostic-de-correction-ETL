// Avancement de la réparation d'un incident, déduit de son état : utilisé par la page de
// l'incident pour montrer l'agent au travail. Fonction pure, testée à part.

export type StepKey = "received" | "diagnosed" | "fixed" | "tested" | "review";
export type StepState = "done" | "current" | "pending" | "failed";
export type Step = { key: StepKey; state: StepState };

type IncidentLike = { status: string; escalated_at?: string | null };
type FixLike = { attempt: number; status: string; pr_url?: string | null };

// Un correctif rejeté a été testé puis soumis : la réparation s'arrête à la validation, elle
// ne revient pas à l'étape de test (l'incident est clos, un humain reprend la main).
const TESTED = new Set(["tested", "submitted", "approved", "applied", "rolled_back", "rejected"]);
const REVIEWED = new Set(["submitted", "approved", "applied", "rolled_back"]);
const CLOSED = new Set(["resolved", "rejected"]);
// Au-delà, l'agent s'arrête et confie la panne à un humain (chapitre 4).
export const MAX_ATTEMPTS = 3;

export function repairProgress(
  incident: IncidentLike,
  diagnosis: unknown | null,
  fixes: FixLike[],
): Step[] {
  const latest = [...fixes].sort((a, b) => b.attempt - a.attempt)[0];
  const closed = CLOSED.has(incident.status);
  const exhausted = latest?.status === "test_failed" && latest.attempt >= MAX_ATTEMPTS;

  const diagnosed: StepState = diagnosis ? "done" : closed ? "pending" : "current";
  let fixed: StepState = "pending";
  let tested: StepState = "pending";
  let review: StepState = "pending";
  if (diagnosis) {
    if (!latest) fixed = closed ? "pending" : "current";
    else {
      fixed = "done";
      if (TESTED.has(latest.status)) tested = "done";
      else if (latest.status === "test_failed") tested = exhausted ? "failed" : "current";
      else tested = "current";
    }
  }
  if (latest && REVIEWED.has(latest.status)) review = "done";
  else if (latest?.status === "rejected") review = "failed";
  else if (tested === "done") review = "current";
  if (incident.status === "resolved") review = "done";
  const steps: Step[] = [
    { key: "received", state: "done" },
    { key: "diagnosed", state: diagnosed },
    { key: "fixed", state: fixed },
    { key: "tested", state: tested },
    { key: "review", state: review },
  ];
  // Escaladé (tentatives ou budget épuisés) : l'étape en cours ne se fera pas par l'agent.
  if (incident.escalated_at && !closed) {
    return steps.map((s) => (s.state === "current" ? { ...s, state: "failed" } : s));
  }
  return steps;
}

// L'agent travaille encore : la page se rafraîchit vite tant que c'est le cas.
export function agentWorking(incident: IncidentLike, steps: Step[]): boolean {
  if (CLOSED.has(incident.status)) return false;
  return steps.some((s) => s.state === "current" && s.key !== "review");
}

// Rail miniature des listes : seul le statut de l'incident est connu, sans ses correctifs.
const STATUS_RAIL: Record<string, StepState[]> = {
  open: ["done", "current", "pending", "pending", "pending"],
  diagnosed: ["done", "done", "current", "pending", "pending"],
  awaiting_validation: ["done", "done", "done", "done", "current"],
  verifying: ["done", "done", "done", "done", "done"],
  resolved: ["done", "done", "done", "done", "done"],
  rejected: ["done", "done", "done", "done", "failed"],
};
const STEP_KEYS: StepKey[] = ["received", "diagnosed", "fixed", "tested", "review"];

export function railFromStatus(incident: IncidentLike): Step[] {
  const states = STATUS_RAIL[incident.status] ?? STATUS_RAIL.open;
  const escalated = Boolean(incident.escalated_at) && !CLOSED.has(incident.status);
  return STEP_KEYS.map((key, index) => ({
    key,
    state: escalated && states[index] === "current" ? "failed" : states[index],
  }));
}
