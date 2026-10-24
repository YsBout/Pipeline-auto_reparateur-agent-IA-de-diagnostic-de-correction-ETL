import { Suspense } from "react";

import { ValidationsView } from "./validations-view";

// `?fix=…&via=email` : lien de l'e-mail de notification, lu derrière une frontière Suspense.
export default function ValidationsPage() {
  return (
    <Suspense fallback={null}>
      <ValidationsView />
    </Suspense>
  );
}
