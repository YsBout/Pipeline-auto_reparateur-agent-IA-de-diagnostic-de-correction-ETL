"use client";

import { useApp } from "@/components/app-context";

// Graphe d'un pipeline sans noms : sources, transformations, sorties. Le nœud « e » tombe en
// panne ; tout ce qui en dépend s'éteint le temps de la réparation.
const NODES = {
  a: [40, 56],
  b: [40, 128],
  c: [40, 200],
  d: [150, 56],
  f: [150, 128],
  e: [150, 200],
  g: [262, 92],
  h: [262, 164],
  i: [374, 128],
} as const;
type Node = keyof typeof NODES;
const EDGES: [Node, Node][] = [
  ["a", "d"],
  ["b", "f"],
  ["c", "e"],
  ["d", "g"],
  ["f", "g"],
  ["f", "h"],
  ["e", "h"],
  ["e", "g"],
  ["g", "i"],
  ["h", "i"],
];
const FAILED: Node = "e";
const DOWNSTREAM = new Set<Node>(["e", "g", "h", "i"]);

function edgePath(from: Node, to: Node): string {
  const [x1, y1] = NODES[from];
  const [x2, y2] = NODES[to];
  const mid = (x1 + x2) / 2;
  return `M${x1} ${y1} C${mid} ${y1} ${mid} ${y2} ${x2} ${y2}`;
}

// Classes de l'animation : voir « Boucle de réparation » dans globals.css.
const t = (...names: string[]) => ["rl-timed", ...names.map((n) => `rl-${n}`)].join(" ");

// La réparation racontée sans un mot de trop : panne, diagnostic, correctif sur une branche,
// contrôles en sandbox, Pull Request envoyée. Le rail sous le graphe suit la même horloge.
export function RepairLoop() {
  const { t: m } = useApp();
  const steps = [m.stepReceived, m.stepDiagnosed, m.stepFixed, m.stepTested, m.stepReview];
  const [fx, fy] = NODES[FAILED];
  return (
    <figure className={`rl-loop w-full max-w-lg space-y-8`} role="img" aria-label={`${m.storyTitle}. ${m.storyCaption}`}>
      <svg viewBox="0 0 460 340" className="w-full" fill="none" aria-hidden="true">
        {/* Liens du graphe : trait de fond, puis données qui circulent */}
        {EDGES.map(([from, to]) => {
          const path = edgePath(from, to);
          const down = DOWNSTREAM.has(from);
          return (
            <g key={`${from}${to}`} className={down ? t("down") : undefined}>
              <path d={path} stroke="var(--line)" strokeWidth={1.5} />
              <path d={path} stroke="var(--neutral-1)" strokeWidth={1.5} strokeLinecap="round" className="rl-flow" />
            </g>
          );
        })}

        {/* Nœuds */}
        {(Object.keys(NODES) as Node[]).map((key) => {
          const [x, y] = NODES[key];
          const down = DOWNSTREAM.has(key) && key !== FAILED;
          return (
            <circle
              key={key}
              cx={x}
              cy={y}
              r={key === "i" ? 8 : 6}
              fill="var(--surface)"
              stroke="var(--neutral-1)"
              strokeWidth={1.5}
              className={down ? t("down") : undefined}
            />
          );
        })}

        {/* Le nœud en panne, le diagnostic, puis la réparation */}
        <circle cx={fx} cy={fy} r={6} fill="#ef4444" stroke="#ef4444" strokeWidth={1.5} className={t("failed")} />
        <g className={t("diagnosis")}>
          <circle cx={fx} cy={fy} r={15} stroke="var(--brand)" strokeWidth={1.5} strokeDasharray="4 5" className="rl-spin" />
        </g>
        <g className={t("healed")}>
          <circle cx={fx} cy={fy} r={11} stroke="var(--brand)" strokeWidth={1.5} />
          <circle cx={fx} cy={fy} r={6} fill="var(--brand)" />
        </g>

        {/* Dépôt : branche principale, branche du correctif, contrôles, Pull Request */}
        <path d="M24 312 H300" stroke="var(--line)" strokeWidth={2} />
        {[48, 84].map((x) => (
          <circle key={x} cx={x} cy={312} r={4} fill="var(--surface)" stroke="var(--neutral-1)" strokeWidth={1.5} />
        ))}
        <path d={`M${fx} ${fy + 12} V264`} pathLength={1} stroke="var(--brand)" strokeWidth={1.5} strokeDasharray="1" className={t("draw", "fix")} />
        <path d={`M112 312 C132 312 130 272 ${fx} 272`} pathLength={1} stroke="var(--brand)" strokeWidth={2} className={t("draw", "branch")} />
        <circle cx={fx} cy={272} r={5} fill="var(--brand)" className={t("commit")} />
        <path d={`M${fx + 5} 272 H300`} pathLength={1} stroke="var(--brand)" strokeWidth={2} className={t("draw", "tests")} />
        {[0, 1, 2, 3, 4, 5, 6].map((index) => (
          <circle
            key={index}
            cx={174 + index * 18}
            cy={272}
            r={3.5}
            strokeWidth={1.5}
            fill="var(--brand)"
            stroke="var(--brand)"
            className={t(`dot${index}`)}
          />
        ))}
        <g className={t("pr")}>
          <rect x={304} y={252} width={150} height={40} rx={8} fill="var(--brand-soft)" stroke="var(--brand)" strokeOpacity={0.4} />
          {/* Icône de Pull Request */}
          <g stroke="var(--brand-ink)" strokeWidth={1.5} strokeLinecap="round" fill="none">
            <circle cx={316} cy={265} r={2.5} />
            <circle cx={316} cy={280} r={2.5} />
            <path d="M316 267.5 V277.5" />
            <circle cx={327} cy={280} r={2.5} />
            <path d="M327 277.5 V269 a3 3 0 0 0 -3 -3 H321" />
          </g>
          <text x={338} y={269} fontSize={11} fontWeight={500} fill="var(--brand-ink)">
            {m.loopPr}
          </text>
          <text x={338} y={283} fontSize={10} fill="var(--brand-ink)" opacity={0.75}>
            {m.loopPrMeta}
          </text>
        </g>
      </svg>

      <div className="space-y-3" aria-hidden="true">
        <div className="grid grid-cols-5 gap-1">
          {steps.map((label, index) => (
            <span
              key={label}
              className={`h-1 rounded-sm ${index < 4 ? "bg-[var(--neutral-1)]" : "bg-brand"} ${t(`seg${index + 1}`)}`}
            />
          ))}
        </div>
        <div className="grid grid-cols-5 gap-1 text-xs">
          {steps.map((label, index) => (
            <span key={label} className={t(`label${index + 1}`)}>
              {label}
            </span>
          ))}
        </div>
      </div>
      <figcaption className="space-y-1" aria-hidden="true">
        <p className="text-sm font-medium">{m.storyTitle}</p>
        <p className="text-sm text-muted">{m.storyCaption}</p>
      </figcaption>
    </figure>
  );
}
