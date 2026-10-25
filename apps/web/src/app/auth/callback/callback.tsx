"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { useApp } from "@/components/app-context";
import { saveSession, sessionFromHash } from "@/lib/auth";

// Retour du lien magique ou du SSO : la session arrive dans le fragment de l'URL, jamais
// envoyé au serveur.
export function Callback() {
  const { t } = useApp();
  const router = useRouter();
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const session = sessionFromHash(window.location.hash);
    // Le fragment porte les jetons : on l'efface de l'historique aussitôt.
    window.history.replaceState(null, "", window.location.pathname);
    if (session) {
      saveSession(session);
      // La page de connexion demande le code TOTP si la double authentification est active.
      router.replace("/login");
    } else {
      // Hors du corps de l'effet : l'échec s'affiche au rendu suivant.
      void Promise.resolve().then(() => setFailed(true));
    }
  }, [router]);

  return (
    <main className="mx-auto max-w-sm px-6 py-16 text-sm">
      {failed ? t.callbackFailed : t.signingIn}
    </main>
  );
}
