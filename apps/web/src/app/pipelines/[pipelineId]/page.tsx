import { Suspense } from "react";

import { PipelineView } from "./pipeline-view";

// L'identifiant n'est connu qu'à la requête : il est lu derrière une frontière Suspense.
export default function PipelinePage({ params }: PageProps<"/pipelines/[pipelineId]">) {
  return (
    <Suspense fallback={null}>
      <PipelineView params={params} />
    </Suspense>
  );
}
