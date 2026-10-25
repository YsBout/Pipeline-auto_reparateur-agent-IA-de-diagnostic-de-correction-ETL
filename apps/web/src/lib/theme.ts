// Thème de l'interface : clair, sombre, ou celui du système (par défaut).
// Module sans "use client" : le layout serveur en lit le script tel quel.

export type Theme = "light" | "dark" | "system";
export const THEME_KEY = "autorepair.theme";

// Exécuté avant l'hydratation : même règle que `applyTheme`, sans dépendance.
export const THEME_SCRIPT = `try{var t=localStorage.getItem("${THEME_KEY}");var d=t==="dark"||(t!=="light"&&matchMedia("(prefers-color-scheme: dark)").matches);document.documentElement.classList.toggle("dark",d)}catch(e){}`;
