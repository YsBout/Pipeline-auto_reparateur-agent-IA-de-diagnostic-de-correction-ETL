import { Suspense } from "react";

import { GitHubCallback } from "./github-callback";

// GitHub renvoie ici après l'installation de l'App (`installation_id`, `code`, `state`).
export default function GitHubCallbackPage() {
  return (
    <Suspense fallback={null}>
      <GitHubCallback />
    </Suspense>
  );
}
