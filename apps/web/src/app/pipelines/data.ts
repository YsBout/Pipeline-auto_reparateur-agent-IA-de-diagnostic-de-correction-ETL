"use client";

import { useApp, useResource } from "@/components/app-context";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { wiring, type WiringNode } from "@/lib/wiring";

export type PipelineRow = {
  pipeline: Schemas["Pipeline"];
  nodes: WiringNode[];
  incidents: Schemas["Incident"][];
};

// Pipelines du tenant, avec leur raccordement et leurs incidents. Connecteurs et connexion
// GitHub ne sont lus qu'avec la gestion des intégrations : sans elle, ces maillons restent
// « réservés » au lieu d'être devinés.
export function usePipelines(tenantId: string) {
  const { membership } = useApp();
  const permissions = membership?.permissions ?? [];
  const canConnect = permissions.includes("connectors:manage");
  const canIncidents = permissions.includes("incidents:read");
  const tenantPaused = membership?.tenant.agent_paused ?? false;
  const path = { tenant_id: tenantId };
  const resource = useResource(
    async () => {
      const [pipelines, incidents, connectors, git] = await Promise.all([
        api.GET("/v1/tenants/{tenant_id}/pipelines", { params: { path } }).then(unwrap),
        canIncidents
          ? api.GET("/v1/tenants/{tenant_id}/incidents", { params: { path, query: { limit: 200 } } }).then(unwrap)
          : Promise.resolve([] as Schemas["Incident"][]),
        canConnect
          ? api.GET("/v1/tenants/{tenant_id}/connectors", { params: { path } }).then(unwrap)
          : Promise.resolve(null),
        // La connexion GitHub est un plus : sans App configurée, le dépôt reste « non vérifié ».
        canConnect
          ? api
              .GET("/v1/tenants/{tenant_id}/git/connections", { params: { path } })
              .then(unwrap)
              .catch(() => [] as Schemas["GitConnection"][])
          : Promise.resolve(null),
      ]);
      const rows: PipelineRow[] = pipelines.map((pipeline) => ({
        pipeline,
        nodes: wiring(pipeline, connectors, git, tenantPaused),
        incidents: incidents.filter((i) => i.pipeline_id === pipeline.id),
      }));
      return { rows, connectors };
    },
    [tenantId, canConnect, canIncidents, tenantPaused],
  );
  return { ...resource, canConnect };
}
