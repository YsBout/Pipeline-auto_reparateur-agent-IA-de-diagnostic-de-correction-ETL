import { Suspense } from "react";

import { IncidentView } from "./incident-view";

// L'identifiant n'est connu qu'à la requête : il est lu derrière une frontière Suspense.
export default function IncidentPage({ params }: PageProps<"/incidents/[incidentId]">) {
  return (
    <Suspense fallback={null}>
      <IncidentView params={params} />
    </Suspense>
  );
}
