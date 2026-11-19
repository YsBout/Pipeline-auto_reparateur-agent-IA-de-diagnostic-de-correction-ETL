"use client";

// Graphiques du tableau de bord, en HTML et CSS : nets à toute largeur, sans dépendance.
// Couleurs des séries : palette validée pour le daltonisme (variables --series-* du thème).
// Chaque graphique a sa légende et une table lisible par les lecteurs d'écran.

import { useState } from "react";

import { niceMax } from "@/lib/charts";

export type Series = { key: string; label: string; color: string };

export function Legend({ series }: { series: Series[] }) {
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
      {series.map((s) => (
        <li key={s.key} className="flex items-center gap-1.5">
          <span className="size-2.5 rounded-sm" style={{ background: s.color }} aria-hidden="true" />
          {s.label}
        </li>
      ))}
    </ul>
  );
}

// Colonnes groupées par jour (ouverts / résolus), infobulle au survol de la journée.
export function ColumnChart({
  points,
  series,
  formatLabel,
  caption,
}: {
  points: { label: string; values: Record<string, number> }[];
  series: Series[];
  formatLabel: (label: string) => string;
  caption: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  // Au moins 1 : une période sans incident garde une échelle lisible.
  const max = Math.max(1, niceMax(Math.max(0, ...points.flatMap((p) => series.map((s) => p.values[s.key] ?? 0)))));
  const ticks = max >= 2 && max % 2 === 0 ? [max, max / 2, 0] : [max, 0];
  const labelEvery = Math.max(1, Math.ceil(points.length / 6));
  const active = hover === null ? null : points[hover];

  return (
    <figure className="space-y-3">
      <Legend series={series} />
      <div className="flex gap-2">
        <div className="flex h-48 flex-col justify-between pb-5 text-right text-[11px] tabular-nums text-muted" aria-hidden="true">
          {ticks.map((tick) => (
            <span key={tick} className="-translate-y-1/2 leading-none first:translate-y-0 last:translate-y-0">
              {tick}
            </span>
          ))}
        </div>
        <div className="relative min-w-0 flex-1" onMouseLeave={() => setHover(null)}>
          <div className="pointer-events-none absolute inset-x-0 top-0 bottom-5 flex flex-col justify-between" aria-hidden="true">
            {ticks.map((tick) => (
              <div key={tick} className="h-px" style={{ background: "var(--grid)" }} />
            ))}
          </div>
          <div className="relative flex h-48 items-stretch" aria-hidden="true">
            {points.map((point, index) => (
              <div
                key={point.label}
                className="group relative flex min-w-0 flex-1 flex-col"
                onMouseEnter={() => setHover(index)}
              >
                <div
                  className={`flex flex-1 items-end justify-center gap-[2px] rounded-sm px-[10%] transition-colors ${
                    hover === index ? "bg-surface-muted" : ""
                  }`}
                >
                  {series.map((s) => {
                    const value = point.values[s.key] ?? 0;
                    return (
                      <div
                        key={s.key}
                        className="w-full max-w-6 rounded-t-[4px]"
                        style={{
                          height: `${(value / max) * 100}%`,
                          minHeight: value > 0 ? 2 : 0,
                          background: s.color,
                        }}
                      />
                    );
                  })}
                </div>
                <div className="h-5 pt-1 text-center text-[11px] text-muted">
                  {index % labelEvery === 0 || index === points.length - 1 ? (
                    <span className="whitespace-nowrap">{formatLabel(point.label)}</span>
                  ) : null}
                </div>
              </div>
            ))}
          </div>
          {active && hover !== null && (
            <div
              className="pointer-events-none absolute top-0 z-10 min-w-36 -translate-x-1/2 rounded-lg border bg-surface px-3 py-2 text-xs shadow-lg"
              style={{ left: `${((hover + 0.5) / points.length) * 100}%` }}
            >
              <p className="mb-1 font-medium">{formatLabel(active.label)}</p>
              {series.map((s) => (
                <p key={s.key} className="flex items-center justify-between gap-4">
                  <span className="flex items-center gap-1.5 text-muted">
                    <span className="size-2 rounded-sm" style={{ background: s.color }} />
                    {s.label}
                  </span>
                  <span className="font-medium tabular-nums">{active.values[s.key] ?? 0}</span>
                </p>
              ))}
            </div>
          )}
        </div>
      </div>
      {/* Données du graphique pour les lecteurs d'écran. Masquées par un bloc et non sur le
          tableau : un tableau ignore la hauteur de 1 px et allongeait la page sous le contenu. */}
      <div className="sr-only">
        <table>
          <caption>{caption}</caption>
          <thead>
            <tr>
              <th scope="col">—</th>
              {series.map((s) => (
                <th key={s.key} scope="col">
                  {s.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {points.map((point) => (
              <tr key={point.label}>
                <th scope="row">{formatLabel(point.label)}</th>
                {series.map((s) => (
                  <td key={s.key}>{point.values[s.key] ?? 0}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </figure>
  );
}

// Barre empilée d'une répartition, suivie de sa légende chiffrée (la légende porte les valeurs :
// certaines teintes claires n'atteignent pas 3:1 sur la surface).
export function StackedBar({
  items,
  formatShare,
  emptyLabel,
}: {
  items: { key: string; label: string; value: number; color: string }[];
  formatShare: (share: number) => string;
  emptyLabel: string;
}) {
  const total = items.reduce((sum, item) => sum + item.value, 0);
  const visible = items.filter((item) => item.value > 0);
  return (
    <div className="space-y-4">
      <div className="flex h-3 gap-[2px] overflow-hidden rounded-full bg-surface-muted" aria-hidden="true">
        {visible.map((item) => (
          <div
            key={item.key}
            className="h-full first:rounded-l-full last:rounded-r-full"
            style={{ width: `${(item.value / total) * 100}%`, background: item.color }}
            title={`${item.label} : ${item.value}`}
          />
        ))}
      </div>
      {total === 0 ? (
        <p className="text-sm text-muted">{emptyLabel}</p>
      ) : (
        <ul className="space-y-2 text-sm">
          {items.map((item) => (
            <li key={item.key} className="flex items-center gap-2">
              <span className="size-2.5 shrink-0 rounded-sm" style={{ background: item.color }} aria-hidden="true" />
              <span className="flex-1 truncate">{item.label}</span>
              <span className="font-medium tabular-nums">{item.value}</span>
              <span className="w-12 text-right text-xs tabular-nums text-muted">
                {formatShare(item.value / total)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// Barres horizontales d'une seule série : la valeur au bout de la barre.
export function BarList({
  items,
  color = "var(--brand)",
}: {
  items: { key: string; label: string; value: number }[];
  color?: string;
}) {
  const max = Math.max(1, ...items.map((item) => item.value));
  return (
    <ul className="space-y-2.5">
      {items.map((item) => (
        <li key={item.key} className="space-y-1">
          <div className="flex items-baseline justify-between text-sm">
            <span>{item.label}</span>
            <span className="font-medium tabular-nums">{item.value}</span>
          </div>
          <div className="h-2 rounded-full bg-surface-muted" aria-hidden="true">
            <div
              className="h-full rounded-full"
              style={{ width: `${(item.value / max) * 100}%`, minWidth: item.value ? 4 : 0, background: color }}
            />
          </div>
        </li>
      ))}
    </ul>
  );
}
