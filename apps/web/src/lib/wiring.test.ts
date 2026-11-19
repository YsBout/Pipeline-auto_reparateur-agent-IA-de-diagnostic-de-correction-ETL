import { describe, expect, it } from "vitest";

import { blockingNode, wiring } from "./wiring";

const pipeline = {
  orchestrator: "airflow",
  external_id: "jaffle_shop_dbt",
  repository: "KIRaDV777/Pipeline-ETL",
  connector_id: "c1",
  source_connector_id: "c2",
  autonomy_level: 1,
  agent_paused: false,
};
const connectors = [
  { id: "c1", name: "Airflow local", kind: "airflow", health: "ok" },
  { id: "c2", name: "Entrepôt", kind: "postgres", health: "error", last_error: "mot de passe refusé" },
];
const git = [{ provider: "github", account_login: "KIRaDV777", repositories: ["kiradv777/pipeline-etl"] }];
const states = (nodes: ReturnType<typeof wiring>) => nodes.map((n) => n.state);

describe("wiring", () => {
  it("donne l'état de chaque maillon, et l'erreur d'une source en panne", () => {
    const nodes = wiring(pipeline, connectors, git, false);
    expect(states(nodes)).toEqual(["ok", "error", "ok", "ok"]);
    expect(nodes[0].detail).toBe("airflow · jaffle_shop_dbt");
    expect(nodes[1].detail).toBe("mot de passe refusé");
    expect(blockingNode(nodes)?.key).toBe("source");
  });

  it("signale ce qui manque, un dépôt hors de l'App et la pause", () => {
    const bare = { ...pipeline, connector_id: null, source_connector_id: null, repository: "autre/depot" };
    expect(states(wiring(bare, connectors, git, true))).toEqual(["missing", "missing", "error", "paused"]);
    expect(states(wiring({ ...bare, repository: "shop" }, connectors, [], false))[2]).toBe("unknown");
  });

  it("ne devine rien quand le rôle ne permet pas de lire les connecteurs", () => {
    expect(states(wiring(pipeline, null, null, false))).toEqual(["hidden", "hidden", "hidden", "ok"]);
  });

  it("traite le webhook comme raccordé, sans connecteur", () => {
    const hook = { ...pipeline, orchestrator: "webhook", connector_id: null };
    expect(wiring(hook, connectors, git, false)[0]).toMatchObject({ state: "ok", value: "webhook" });
  });
});
