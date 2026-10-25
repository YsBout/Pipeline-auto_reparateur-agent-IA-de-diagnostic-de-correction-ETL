// Calculs d'affichage du tableau de bord, sans rendu : testés à part.

// Plus petit maximum « rond » (1, 2, 5 × 10ⁿ) au-dessus de la valeur : graduations lisibles.
export function niceMax(value: number): number {
  if (value <= 0) return 0;
  if (value <= 4) return Math.ceil(value);
  const power = 10 ** Math.floor(Math.log10(value));
  for (const step of [1, 2, 5, 10]) {
    if (value <= step * power) return step * power;
  }
  return 10 * power;
}

export type Trend = { direction: "up" | "down" | "flat"; delta: number };

// Écart à la période précédente ; null quand l'une des deux valeurs manque.
export function trend(current: number | null | undefined, previous: number | null | undefined): Trend | null {
  if (current === null || current === undefined || previous === null || previous === undefined) {
    return null;
  }
  const delta = current - previous;
  if (Math.abs(delta) < 1e-9) return { direction: "flat", delta: 0 };
  return { direction: delta > 0 ? "up" : "down", delta };
}

// Durée en minutes, à l'unité la plus parlante : 45 min, 3 h 20, 2 j 4 h.
export function formatDuration(
  minutes: number | null | undefined,
  units: { minutes: string; hours: string; days: string },
): string | null {
  if (minutes === null || minutes === undefined || !Number.isFinite(minutes)) return null;
  const total = Math.max(0, Math.round(minutes));
  if (total < 60) return `${total} ${units.minutes}`;
  const hours = Math.floor(total / 60);
  if (hours < 24) {
    const rest = total % 60;
    return rest ? `${hours} ${units.hours} ${String(rest).padStart(2, "0")}` : `${hours} ${units.hours}`;
  }
  const days = Math.floor(hours / 24);
  const rest = hours % 24;
  return rest ? `${days} ${units.days} ${rest} ${units.hours}` : `${days} ${units.days}`;
}

// « il y a 5 min », « hier » : temps écoulé depuis une date, dans la langue choisie.
export function timeAgo(value: string | Date, locale: string, now: Date = new Date()): string {
  const seconds = (new Date(value).getTime() - now.getTime()) / 1000;
  const format = new Intl.RelativeTimeFormat(locale, { numeric: "auto" });
  const steps: [Intl.RelativeTimeFormatUnit, number][] = [
    ["second", 60],
    ["minute", 60],
    ["hour", 24],
    ["day", 30],
    ["month", 12],
  ];
  let amount = seconds;
  for (const [unit, size] of steps) {
    if (Math.abs(amount) < size) return format.format(Math.round(amount), unit);
    amount /= size;
  }
  return format.format(Math.round(amount), "year");
}
