"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { useApp } from "@/components/app-context";
import { api, unwrap } from "@/lib/api/client";
import { invitationFromHash, keepPendingInvitation, takePendingInvitation } from "@/lib/invitation";

export function AcceptInvitation() {
  const { t, session, setTenantId, reloadMe } = useApp();
  const router = useRouter();
  const [failed, setFailed] = useState(false);
  const started = useRef(false);

  useEffect(() => {
    if (session === undefined || started.current) return;
    started.current = true;
    const fromLink = invitationFromHash(window.location.hash);
    // Le fragment porte le jeton : on l'efface de l'historique aussitôt.
    window.history.replaceState(null, "", window.location.pathname);
    if (session === null) {
      // Pas encore connecté : le jeton attend la connexion, qui ramène ici.
      if (fromLink) keepPendingInvitation(fromLink);
      router.replace("/login");
      return;
    }
    const token = fromLink ?? takePendingInvitation();
    if (!token) {
      void Promise.resolve().then(() => setFailed(true));
      return;
    }
    api
      .POST("/v1/invitations/accept", { body: { token } })
      .then(unwrap)
      .then((accepted) => {
        setTenantId(accepted.tenant_id);
        reloadMe();
        router.replace("/");
      })
      .catch(() => setFailed(true));
  }, [session, router, setTenantId, reloadMe]);

  return (
    <main className="mx-auto max-w-sm px-6 py-16 text-sm">
      {failed ? t.invitationInvalid : t.acceptInvitation + "…"}
    </main>
  );
}
