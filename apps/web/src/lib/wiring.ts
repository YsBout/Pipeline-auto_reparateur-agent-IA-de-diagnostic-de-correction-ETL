// Raccordement d'un pipeline : ce que l'agent utilise pour lire la panne, tester un correctif
// et le proposer. Chaque maillon a un état ; la fiche et la liste des pipelines l'affichent.
// Fonction pure, testée à part.

export type LinkState = "ok" | "error" | "unknown" | "paused" | "missing" | "hidden";
export type NodeKey = "orchestrator" | "source" | "repository" | "agent";
export type WiringNode = { key: NodeKey; state: LinkState; value: string | null; detail: string | null };

type PipelineLike = {
  orchestrator: string;
  external_id: string;
  repository?: string | null;
  connector_id?: string | null;
  source_connector_id?: string | null;
  autonomy_level: number;
  agent_paused: boolean;
};
type ConnectorLike = { id: string; name: string; kind: string; health: string; last_error?: string | null };
type GitConnectionLike = { provider: string; account_login: string; repositories?: string[] | null };

const HEALTH: Record<string, LinkState> = { ok: "ok", error: "error", unknown: "unknown" };

// `connectors` et `git` valent null quand le rôle ne permet pas de les lire.
export function wiring(
  pipeline: PipelineLike,
  connectors: ConnectorLike[] | null,
  git: GitConnectionLike[] | null,
  tenantPaused: boolean,
): WiringNode[] {
  const byId = new Map((connectors ?? []).map((c) => [c.id, c]));
  const connectorNode = (key: NodeKey, id: string | null | undefined): WiringNode => {
    if (!id) return { key, state: "missing", value: null, detail: null };
    if (connectors === null) return { key, state: "hidden", value: null, detail: null };
    const connector = byId.get(id);
    if (!connector) return { key, state: "missing", value: null, detail: null };
    return {
      key,
      state: HEALTH[connector.health] ?? "unknown",
      value: connector.name,
      detail: connector.health === "error" ? (connector.last_error ?? null) : connector.kind,
    };
  };

  // Le webhook n'a pas de connecteur : les échecs arrivent d'eux-mêmes.
  const orchestrator: WiringNode =
    pipeline.orchestrator === "webhook"
      ? { key: "orchestrator", state: "ok", value: "webhook", detail: pipeline.external_id }
      : { ...connectorNode("orchestrator", pipeline.connector_id), detail: null };
  if (orchestrator.value && pipeline.orchestrator !== "webhook") {
    orchestrator.detail = `${pipeline.orchestrator} · ${pipeline.external_id}`;
  }

  const repo = pipeline.repository?.trim() || null;
  let repository: WiringNode;
  if (!repo) repository = { key: "repository", state: "missing", value: null, detail: null };
  else if (!repo.includes("/")) repository = { key: "repository", state: "unknown", value: repo, detail: "local" };
  else if (git === null) repository = { key: "repository", state: "hidden", value: repo, detail: null };
  else {
    const github = git.find((c) => c.provider === "github");
    const allowed = github?.repositories?.some((r) => r.toLowerCase() === repo.toLowerCase());
    repository = {
      key: "repository",
      state: !github ? "error" : github.repositories == null ? "unknown" : allowed ? "ok" : "error",
      value: repo,
      detail: github ? github.account_login : null,
    };
  }

  const paused = tenantPaused || pipeline.agent_paused;
  const agent: WiringNode = {
    key: "agent",
    state: paused ? "paused" : pipeline.autonomy_level === 0 ? "unknown" : "ok",
    value: String(pipeline.autonomy_level),
    detail: tenantPaused ? "tenant" : null,
  };
  return [orchestrator, connectorNode("source", pipeline.source_connector_id), repository, agent];
}

// Le maillon qui bloque l'agent, s'il y en a un : affiché en tête de liste.
export function blockingNode(nodes: WiringNode[]): WiringNode | null {
  return nodes.find((n) => n.state === "error" || n.state === "paused") ?? null;
}
