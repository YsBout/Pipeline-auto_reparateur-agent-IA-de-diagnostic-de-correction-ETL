// Jeton d'invitation reçu par lien : lu dans le fragment de l'URL (jamais envoyé au serveur
// web) et gardé le temps de la connexion dans le stockage de l'onglet.

const PENDING_KEY = "autorepair.invitation";

export function invitationFromHash(hash: string): string | null {
  return new URLSearchParams(hash.replace(/^#/, "")).get("token");
}

export function keepPendingInvitation(token: string): void {
  try {
    window.sessionStorage.setItem(PENDING_KEY, token);
  } catch {
    // Stockage indisponible : l'invité rouvrira le lien après s'être connecté.
  }
}

export function takePendingInvitation(): string | null {
  try {
    const token = window.sessionStorage.getItem(PENDING_KEY);
    window.sessionStorage.removeItem(PENDING_KEY);
    return token;
  } catch {
    return null;
  }
}

export function hasPendingInvitation(): boolean {
  try {
    return window.sessionStorage.getItem(PENDING_KEY) !== null;
  } catch {
    return false;
  }
}
