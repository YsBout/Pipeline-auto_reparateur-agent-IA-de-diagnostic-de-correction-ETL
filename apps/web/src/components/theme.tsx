"use client";

import { useEffect, useSyncExternalStore } from "react";

import { type Theme, THEME_KEY } from "@/lib/theme";

import { useApp } from "./app-context";
import { MonitorIcon, MoonIcon, SunIcon } from "./icons";

const THEMES: readonly Theme[] = ["light", "dark", "system"];

function readTheme(): Theme {
  try {
    const value = window.localStorage.getItem(THEME_KEY);
    return value === "light" || value === "dark" ? value : "system";
  } catch {
    return "system";
  }
}

function subscribe(onChange: () => void): () => void {
  const media = window.matchMedia("(prefers-color-scheme: dark)");
  window.addEventListener("autorepair:theme", onChange);
  window.addEventListener("storage", onChange);
  media.addEventListener("change", onChange);
  return () => {
    window.removeEventListener("autorepair:theme", onChange);
    window.removeEventListener("storage", onChange);
    media.removeEventListener("change", onChange);
  };
}

function applyTheme(theme: Theme): void {
  const dark =
    theme === "dark" ||
    (theme === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
}

export function useTheme(): [Theme | undefined, (theme: Theme) => void] {
  const theme = useSyncExternalStore(subscribe, readTheme, () => undefined);
  useEffect(() => {
    // Suit aussi le système quand le choix est « système ».
    if (theme) applyTheme(theme);
  }, [theme]);
  const setTheme = (value: Theme) => {
    try {
      if (value === "system") window.localStorage.removeItem(THEME_KEY);
      else window.localStorage.setItem(THEME_KEY, value);
    } catch {
      // Stockage indisponible : le choix vaut pour cette page seulement.
      applyTheme(value);
    }
    window.dispatchEvent(new Event("autorepair:theme"));
  };
  return [theme, setTheme];
}

// Sélecteur à trois positions : clair, sombre, celui du système.
export function ThemeToggle() {
  const { t } = useApp();
  const [theme, setTheme] = useTheme();
  const labels: Record<Theme, string> = {
    light: t.themeLight,
    dark: t.themeDark,
    system: t.themeSystem,
  };
  const icons = { light: SunIcon, dark: MoonIcon, system: MonitorIcon };
  return (
    <div
      role="radiogroup"
      aria-label={t.theme}
      className="inline-flex rounded-lg border bg-surface-muted p-0.5"
    >
      {THEMES.map((value) => {
        const Icon = icons[value];
        const active = theme === value;
        return (
          <button
            key={value}
            type="button"
            role="radio"
            aria-checked={active}
            title={labels[value]}
            onClick={() => setTheme(value)}
            className={`rounded-md p-1.5 transition-colors ${
              active ? "bg-surface text-foreground shadow-sm" : "text-muted hover:text-foreground"
            }`}
          >
            <Icon className="size-4" />
            <span className="sr-only">{labels[value]}</span>
          </button>
        );
      })}
    </div>
  );
}
