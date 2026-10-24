// Textes de l'interface en français et en anglais (chapitre 9). Le français fait référence :
// l'anglais doit porter exactement les mêmes clés, ce que le typage vérifie.

const fr = {
  appName: "Pipeline auto-réparateur",
  loading: "Chargement…",
  retry: "Réessayer",
  language: "Langue",
  // Connexion
  signIn: "Connexion",
  signInTitle: "Se connecter",
  email: "E-mail",
  password: "Mot de passe",
  signInWithPassword: "Se connecter",
  orMagicLink: "ou recevoir un lien de connexion par e-mail",
  sendMagicLink: "Envoyer le lien",
  magicLinkSent: "Lien envoyé : ouvrez l'e-mail pour vous connecter.",
  signOut: "Se déconnecter",
  signingIn: "Connexion…",
  callbackFailed: "Lien de connexion invalide ou expiré.",
  sessionExpired: "Session expirée : reconnectez-vous.",
  // Navigation
  dashboard: "Tableau de bord",
  validations: "File de validation",
  incidents: "Incidents",
  tenant: "Tenant",
  noTenant: "Vous n'êtes membre d'aucun tenant.",
  agentPaused: "Agent en pause",
  // Tableau de bord
  last30Days: "30 derniers jours",
  openIncidents: "Incidents ouverts",
  repairRate: "Taux de réparation",
  meanTimeToValidation: "Temps moyen jusqu'à la validation",
  meanTimeToResolution: "Temps moyen jusqu'à la résolution",
  falseCorrections: "Fausses corrections",
  appliedFixes: "Correctifs appliqués",
  escalations: "Escalades vers un humain",
  llmCost: "Coût LLM",
  minutes: "min",
  notAvailable: "—",
  // File de validation
  pendingFixes: "Correctifs en attente de décision",
  queueEmpty: "Aucun correctif n'attend de décision.",
  risk: "Risque",
  riskLow: "faible",
  riskMedium: "moyen",
  riskHigh: "élevé",
  riskUnknown: "non évalué",
  allRisks: "Tous les risques",
  confidence: "Confiance",
  submittedAt: "Soumis le",
  cause: "Cause",
  error: "Erreur",
  fix: "Correctif",
  proof: "Preuve de test en sandbox",
  impact: "Rayon d'impact",
  filesChanged: "Fichiers modifiés",
  newFiles: "Nouveaux fichiers",
  reasons: "Points d'attention",
  pullRequest: "Voir la Pull Request",
  approve: "Approuver",
  reject: "Rejeter",
  rejectComment: "Motif du rejet (obligatoire)",
  confirmReject: "Confirmer le rejet",
  cancel: "Annuler",
  readOnly: "Lecture seule : la décision revient aux validateurs.",
  checkPassed: "réussi",
  checkFailed: "échoué",
  checkSkipped: "non évalué",
  // Incidents
  status: "État",
  pipeline: "Pipeline",
  category: "Catégorie",
  occurrences: "Occurrences",
  openedAt: "Ouvert le",
  noIncidents: "Aucun incident.",
  diagnosis: "Diagnostic",
  noDiagnosis: "Pas encore de diagnostic.",
  fixes: "Correctifs proposés",
  noFixes: "Aucun correctif proposé.",
  attempt: "Tentative",
  evidence: "Preuves",
  traceback: "Trace d'appels",
  backToIncidents: "Retour aux incidents",
  statusOpen: "ouvert",
  statusDiagnosed: "diagnostiqué",
  statusAwaitingValidation: "en validation",
  statusVerifying: "en vérification",
  statusResolved: "résolu",
  statusRejected: "rejeté",
  fixProposed: "proposé",
  fixTested: "prouvé en sandbox",
  fixTestFailed: "test échoué",
  fixSubmitted: "soumis",
  fixApproved: "approuvé",
  fixRejected: "rejeté",
  fixApplied: "appliqué",
  fixRolledBack: "annulé",
  methodRules: "règles",
  methodLlm: "LLM",
} as const;

export type Messages = { readonly [K in keyof typeof fr]: string };

const en: Messages = {
  appName: "Self-healing pipeline",
  loading: "Loading…",
  retry: "Retry",
  language: "Language",
  signIn: "Sign in",
  signInTitle: "Sign in",
  email: "Email",
  password: "Password",
  signInWithPassword: "Sign in",
  orMagicLink: "or get a sign-in link by email",
  sendMagicLink: "Send link",
  magicLinkSent: "Link sent: open the email to sign in.",
  signOut: "Sign out",
  signingIn: "Signing in…",
  callbackFailed: "Invalid or expired sign-in link.",
  sessionExpired: "Session expired: please sign in again.",
  dashboard: "Dashboard",
  validations: "Validation queue",
  incidents: "Incidents",
  tenant: "Tenant",
  noTenant: "You are not a member of any tenant.",
  agentPaused: "Agent paused",
  last30Days: "Last 30 days",
  openIncidents: "Open incidents",
  repairRate: "Repair rate",
  meanTimeToValidation: "Mean time to validation",
  meanTimeToResolution: "Mean time to resolution",
  falseCorrections: "False corrections",
  appliedFixes: "Applied fixes",
  escalations: "Escalations to a human",
  llmCost: "LLM cost",
  minutes: "min",
  notAvailable: "—",
  pendingFixes: "Fixes awaiting a decision",
  queueEmpty: "No fix is awaiting a decision.",
  risk: "Risk",
  riskLow: "low",
  riskMedium: "medium",
  riskHigh: "high",
  riskUnknown: "not assessed",
  allRisks: "All risks",
  confidence: "Confidence",
  submittedAt: "Submitted on",
  cause: "Cause",
  error: "Error",
  fix: "Fix",
  proof: "Sandbox test evidence",
  impact: "Blast radius",
  filesChanged: "Changed files",
  newFiles: "New files",
  reasons: "Points of attention",
  pullRequest: "View the pull request",
  approve: "Approve",
  reject: "Reject",
  rejectComment: "Reason for rejection (required)",
  confirmReject: "Confirm rejection",
  cancel: "Cancel",
  readOnly: "Read only: validators make the decision.",
  checkPassed: "passed",
  checkFailed: "failed",
  checkSkipped: "not assessed",
  status: "Status",
  pipeline: "Pipeline",
  category: "Category",
  occurrences: "Occurrences",
  openedAt: "Opened on",
  noIncidents: "No incidents.",
  diagnosis: "Diagnosis",
  noDiagnosis: "No diagnosis yet.",
  fixes: "Proposed fixes",
  noFixes: "No fix proposed.",
  attempt: "Attempt",
  evidence: "Evidence",
  traceback: "Traceback",
  backToIncidents: "Back to incidents",
  statusOpen: "open",
  statusDiagnosed: "diagnosed",
  statusAwaitingValidation: "awaiting validation",
  statusVerifying: "verifying",
  statusResolved: "resolved",
  statusRejected: "rejected",
  fixProposed: "proposed",
  fixTested: "proven in sandbox",
  fixTestFailed: "test failed",
  fixSubmitted: "submitted",
  fixApproved: "approved",
  fixRejected: "rejected",
  fixApplied: "applied",
  fixRolledBack: "rolled back",
  methodRules: "rules",
  methodLlm: "LLM",
};

export const LOCALES = { fr, en } as const;
export type Locale = keyof typeof LOCALES;
export const DEFAULT_LOCALE: Locale = "fr";

export function pickLocale(preferred: readonly string[]): Locale {
  for (const tag of preferred) {
    const base = tag.toLowerCase().split("-")[0];
    if (base in LOCALES) return base as Locale;
  }
  return DEFAULT_LOCALE;
}

const STATUS_KEYS = {
  open: "statusOpen",
  diagnosed: "statusDiagnosed",
  awaiting_validation: "statusAwaitingValidation",
  verifying: "statusVerifying",
  resolved: "statusResolved",
  rejected: "statusRejected",
} as const satisfies Record<string, keyof Messages>;

export function statusLabel(messages: Messages, status: string): string {
  const key = STATUS_KEYS[status as keyof typeof STATUS_KEYS];
  return key ? messages[key] : status;
}

const FIX_STATUS_KEYS = {
  proposed: "fixProposed",
  tested: "fixTested",
  test_failed: "fixTestFailed",
  submitted: "fixSubmitted",
  approved: "fixApproved",
  rejected: "fixRejected",
  applied: "fixApplied",
  rolled_back: "fixRolledBack",
} as const satisfies Record<string, keyof Messages>;

export function fixStatusLabel(messages: Messages, status: string): string {
  const key = FIX_STATUS_KEYS[status as keyof typeof FIX_STATUS_KEYS];
  return key ? messages[key] : status;
}

export function methodLabel(messages: Messages, method: string): string {
  return method === "rules" ? messages.methodRules : method === "llm" ? messages.methodLlm : method;
}

const RISK_KEYS = { low: "riskLow", medium: "riskMedium", high: "riskHigh" } as const;

export function riskLabel(messages: Messages, level: string | null | undefined): string {
  const key = level ? RISK_KEYS[level as keyof typeof RISK_KEYS] : undefined;
  return key ? messages[key] : messages.riskUnknown;
}

export function formatDate(locale: Locale, value: string): string {
  return new Intl.DateTimeFormat(locale === "fr" ? "fr-FR" : "en-GB", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value));
}

export function formatPercent(locale: Locale, value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return new Intl.NumberFormat(locale === "fr" ? "fr-FR" : "en-GB", {
    style: "percent",
    maximumFractionDigits: 1,
  }).format(value);
}
