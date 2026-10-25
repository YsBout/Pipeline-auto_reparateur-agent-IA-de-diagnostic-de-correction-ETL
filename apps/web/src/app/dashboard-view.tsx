"use client";

import Link from "next/link";
import { useState, type ComponentType, type ReactNode, type SVGProps } from "react";

import { useApp, useLiveResource } from "@/components/app-context";
import { BarList, ColumnChart, StackedBar } from "@/components/charts";
import { DemoButton, DemoPanel, useDemoAvailable } from "@/components/demo";
import {
  ArrowDownIcon,
  ArrowRightIcon,
  ArrowUpIcon,
  CheckIcon,
  ClockIcon,
  IncidentIcon,
  PauseIcon,
  PlugIcon,
  RefreshIcon,
  SparkIcon,
  ValidationIcon,
  WrenchIcon,
} from "@/components/icons";
import { AppShell, ErrorBox } from "@/components/shell";
import { Badge, EmptyState, PageHeader, Panel, Skeleton, StatusBadge, TextLink } from "@/components/ui";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { formatDuration, timeAgo, trend, type Trend } from "@/lib/charts";
import { formatPercent, type Messages, statusLabel } from "@/lib/i18n";

type Dashboard = Schemas["Dashboard"];
type Icon = ComponentType<SVGProps<SVGSVGElement>>;

const PERIODS = [7, 30, 90] as const;
const REFRESH_MS = 60_000;
// Objectifs du cahier des charges (indicateurs de qualité de l'agent).
const REPAIR_TARGET = 0.7;
const FALSE_CORRECTION_LIMIT = 0.02;
// Ordre fixe des états : la couleur suit l'état, jamais son rang.
const STATUS_ORDER = ["open", "diagnosed", "awaiting_validation", "verifying", "resolved", "rejected"];
const ORIGINS = ["rule", "memory", "llm"] as const;

export function DashboardView() {
  return <AppShell>{(tenantId) => <DashboardPage tenantId={tenantId} />}</AppShell>;
}

function intlLocale(locale: string): string {
  return locale === "fr" ? "fr-FR" : "en-GB";
}

function DashboardPage({ tenantId }: { tenantId: string }) {
  const { t, locale, membership } = useApp();
  const [days, setDays] = useState<(typeof PERIODS)[number]>(30);
  const path = { tenant_id: tenantId };
  const board = useLiveResource(
    () =>
      api
        .GET("/v1/tenants/{tenant_id}/dashboard", { params: { path, query: { days } } })
        .then(unwrap),
    [tenantId, days],
    REFRESH_MS,
  );
  // Incidents récents : bloc indépendant, son échec (droits, réseau) n'empêche pas le reste.
  const recent = useLiveResource(
    () =>
      Promise.all([
        api.GET("/v1/tenants/{tenant_id}/incidents", { params: { path, query: { limit: 6 } } }).then(unwrap),
        api.GET("/v1/tenants/{tenant_id}/pipelines", { params: { path } }).then(unwrap),
      ]),
    [tenantId],
    REFRESH_MS,
  );
  const reloadAll = () => {
    board.reload();
    recent.reload();
  };

  const demoAvailable = useDemoAvailable();
  const [showDemo, setShowDemo] = useState(false);
  const periodLabel = t.lastDays.replace("{n}", String(days));
  const data = board.data;
  const neverUsed =
    data !== null && data.open_incidents === 0 && data.incidents_opened === 0 && data.previous_incidents_opened === 0;

  return (
    <div className="space-y-6">
      <PageHeader
        title={t.dashboard}
        description={t.dashboardIntro.replace("{period}", periodLabel.toLowerCase())}
        actions={
          <>
            {demoAvailable && !neverUsed && !showDemo && <DemoButton onClick={() => setShowDemo(true)} />}
            <PeriodPicker value={days} onChange={setDays} />
            <button
              type="button"
              onClick={reloadAll}
              className="inline-flex items-center gap-2 rounded-lg border bg-surface px-3 py-1.5 text-sm text-muted shadow-sm hover:text-foreground"
              title={t.refresh}
            >
              <RefreshIcon className={`size-4 ${board.refreshing ? "animate-spin" : ""}`} />
              <span className="hidden sm:inline">
                {board.updatedAt
                  ? t.updatedAgo.replace("{when}", timeAgo(new Date(board.updatedAt), intlLocale(locale)))
                  : t.loading}
              </span>
              <span className="sr-only sm:hidden">{t.refresh}</span>
            </button>
          </>
        }
      />

      {membership?.tenant.agent_paused && (
        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200">
          <PauseIcon className="size-4 shrink-0" />
          <p className="flex-1">{t.agentPausedBanner}</p>
          <Link href="/admin" className="font-medium underline">
            {t.administration}
          </Link>
        </div>
      )}

      {board.error && !data && <ErrorBox message={board.error} onRetry={board.reload} />}
      {board.error && data && (
        <p role="status" className="text-xs text-amber-700 dark:text-amber-300">
          {t.refreshFailed}
        </p>
      )}

      {!data ? (
        !board.error && <DashboardSkeleton />
      ) : (
        <>
          {demoAvailable && (neverUsed || showDemo) && (
            <DemoPanel tenantId={tenantId} onClose={neverUsed ? undefined : () => setShowDemo(false)} />
          )}
          {neverUsed && <Onboarding />}
          <ActionRow data={data} periodLabel={periodLabel} />
          <QualityRow data={data} />
          <div className="grid gap-6 xl:grid-cols-3">
            <Panel
              className="xl:col-span-2"
              title={t.activity}
              description={t.activityHelp.replace("{period}", periodLabel.toLowerCase())}
            >
              <ColumnChart
                caption={t.activity}
                series={[
                  { key: "opened", label: t.incidentsOpenedSeries, color: "var(--series-2)" },
                  { key: "resolved", label: t.incidentsResolvedSeries, color: "var(--series-1)" },
                ]}
                points={data.daily.map((d) => ({
                  label: d.day,
                  values: { opened: d.opened, resolved: d.resolved },
                }))}
                formatLabel={(day) =>
                  new Intl.DateTimeFormat(intlLocale(locale), { day: "numeric", month: "short" }).format(
                    new Date(`${day}T00:00:00Z`),
                  )
                }
              />
            </Panel>
            <Panel title={t.statusBreakdown} description={periodLabel}>
              <StackedBar
                emptyLabel={t.noIncidentsInPeriod}
                formatShare={(share) => formatPercent(locale, share)}
                items={STATUS_ORDER.map((status, index) => ({
                  key: status,
                  label: statusLabel(t, status),
                  value: data.incidents_by_status[status] ?? 0,
                  color: `var(--series-${index + 1})`,
                }))}
              />
            </Panel>
          </div>
          <div className="grid gap-6 xl:grid-cols-3">
            <RecentIncidents
              className="xl:col-span-2"
              data={recent.data}
              error={recent.error}
              onRetry={recent.reload}
            />
            <FixesPanel data={data} periodLabel={periodLabel} />
          </div>
        </>
      )}
    </div>
  );
}

function PeriodPicker({
  value,
  onChange,
}: {
  value: number;
  onChange: (days: (typeof PERIODS)[number]) => void;
}) {
  const { t } = useApp();
  return (
    <div role="radiogroup" aria-label={t.period} className="inline-flex rounded-lg border bg-surface-muted p-0.5 text-sm">
      {PERIODS.map((days) => (
        <button
          key={days}
          type="button"
          role="radio"
          aria-checked={value === days}
          onClick={() => onChange(days)}
          className={`rounded-md px-3 py-1 font-medium transition-colors ${
            value === days ? "bg-surface text-foreground shadow-sm" : "text-muted hover:text-foreground"
          }`}
        >
          {t.daysShort.replace("{n}", String(days))}
        </button>
      ))}
    </div>
  );
}

// Ce qui attend une action humaine, en premier : c'est la raison d'ouvrir la page.
function ActionRow({ data, periodLabel }: { data: Dashboard; periodLabel: string }) {
  const { t } = useApp();
  const pending = data.pending_validations;
  return (
    <div className="grid gap-4 md:grid-cols-3">
      <Link
        href="/validations"
        className={`group relative overflow-hidden rounded-xl border p-5 shadow-sm transition-shadow hover:shadow-md ${
          pending > 0
            ? "border-transparent bg-gradient-to-br from-indigo-600 to-violet-600 text-white"
            : "bg-surface"
        }`}
      >
        <div className="flex items-center justify-between">
          <p className={`text-sm font-medium ${pending > 0 ? "text-indigo-100" : "text-muted"}`}>
            {t.awaitingDecision}
          </p>
          <ValidationIcon className={`size-5 ${pending > 0 ? "text-indigo-200" : "text-muted"}`} />
        </div>
        <p className="mt-3 text-4xl font-semibold tabular-nums tracking-tight">{pending}</p>
        <p className={`mt-3 inline-flex items-center gap-1 text-sm font-medium ${pending > 0 ? "text-white" : "text-brand"}`}>
          {pending > 0 ? t.reviewNow : t.queueClear}
          <ArrowRightIcon className="size-4 transition-transform group-hover:translate-x-0.5" />
        </p>
      </Link>
      <ActionTile
        href="/incidents"
        icon={IncidentIcon}
        label={t.openIncidents}
        value={data.open_incidents}
        footer={t.openedInPeriod.replace("{n}", String(data.incidents_opened)).replace("{period}", periodLabel.toLowerCase())}
        trend={trend(data.incidents_opened, data.previous_incidents_opened)}
        upIsGood={false}
      />
      <ActionTile
        icon={SparkIcon}
        label={t.escalations}
        value={data.escalations}
        footer={t.escalationsHelp}
      />
    </div>
  );
}

function ActionTile({
  href,
  icon: Icon,
  label,
  value,
  footer,
  trend: change,
  upIsGood,
}: {
  href?: string;
  icon: Icon;
  label: string;
  value: number;
  footer: string;
  trend?: Trend | null;
  upIsGood?: boolean;
}) {
  const content = (
    <>
      <div className="flex items-center justify-between">
        <p className="text-sm font-medium text-muted">{label}</p>
        <Icon className="size-5 text-muted" />
      </div>
      <p className="mt-3 text-4xl font-semibold tabular-nums tracking-tight">{value}</p>
      <p className="mt-3 flex flex-wrap items-center gap-2 text-sm text-muted">
        {footer}
        {change && <TrendBadge trend={change} upIsGood={upIsGood ?? true} format={(d) => String(Math.abs(d))} />}
      </p>
    </>
  );
  const className = "rounded-xl border bg-surface p-5 shadow-sm";
  return href ? (
    <Link href={href} className={`${className} transition-shadow hover:shadow-md`}>
      {content}
    </Link>
  ) : (
    <div className={className}>{content}</div>
  );
}

// Écart à la période précédente : flèche + valeur, la couleur dit si c'est une bonne nouvelle.
function TrendBadge({
  trend: change,
  upIsGood,
  format,
}: {
  trend: Trend;
  upIsGood: boolean;
  format: (delta: number) => string;
}) {
  const { t } = useApp();
  // Sans écart, rien à signaler.
  if (change.direction === "flat") return null;
  const good = (change.direction === "up") === upIsGood;
  const Arrow = change.direction === "up" ? ArrowUpIcon : ArrowDownIcon;
  return (
    <span
      className={`inline-flex items-center gap-0.5 rounded-full px-1.5 py-0.5 text-xs font-medium ${
        good
          ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300"
          : "bg-red-50 text-red-700 dark:bg-red-950 dark:text-red-300"
      }`}
      title={t.vsPreviousPeriod}
    >
      <Arrow className="size-3" />
      {format(change.delta)}
      <span className="sr-only"> {t.vsPreviousPeriod}</span>
    </span>
  );
}

// Indicateurs de qualité de l'agent, comparés aux objectifs du cahier des charges.
function QualityRow({ data }: { data: Dashboard }) {
  const { t, locale } = useApp();
  const units = { minutes: t.minutes, hours: t.hoursShort, days: t.daysUnit };
  const points = (delta: number) =>
    `${new Intl.NumberFormat(intlLocale(locale), { maximumFractionDigits: 1 }).format(Math.abs(delta) * 100)} ${t.pointsShort}`;
  const repair = data.repair_rate;
  const falseRate = data.false_correction_rate;
  return (
    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
      <Panel>
        <div className="flex items-center justify-between">
          <p className="text-sm font-medium text-muted">{t.repairRate}</p>
          <TargetBadge met={repair === null || repair === undefined ? null : repair >= REPAIR_TARGET} />
        </div>
        <div className="mt-3 flex items-baseline gap-3">
          <p className="text-4xl font-semibold tabular-nums tracking-tight">{formatPercent(locale, repair)}</p>
          {(() => {
            const change = trend(repair, data.previous_repair_rate);
            return change && <TrendBadge trend={change} upIsGood format={points} />;
          })()}
        </div>
        <Meter value={repair ?? 0} target={REPAIR_TARGET} label={t.targetAtLeast.replace("{value}", formatPercent(locale, REPAIR_TARGET))} />
      </Panel>
      <StatTile
        icon={ClockIcon}
        label={t.meanTimeToValidation}
        value={formatDuration(data.mean_time_to_validation_minutes, units) ?? t.notAvailable}
        help={t.mttvHelp}
      />
      <StatTile
        icon={CheckIcon}
        label={t.meanTimeToResolution}
        value={formatDuration(data.mean_time_to_resolution_minutes, units) ?? t.notAvailable}
        help={t.mttrHelp}
      />
      <Panel>
        <div className="flex items-center justify-between">
          <p className="text-sm font-medium text-muted">{t.falseCorrections}</p>
          <TargetBadge met={falseRate === null || falseRate === undefined ? null : falseRate <= FALSE_CORRECTION_LIMIT} />
        </div>
        <p className="mt-3 text-4xl font-semibold tabular-nums tracking-tight">{formatPercent(locale, falseRate)}</p>
        <p className="mt-3 text-sm text-muted">
          {t.falseCorrectionsHelp
            .replace("{n}", String(data.false_corrections))
            .replace("{total}", String(data.applied_fixes))
            .replace("{limit}", formatPercent(locale, FALSE_CORRECTION_LIMIT))}
        </p>
      </Panel>
    </div>
  );
}

function TargetBadge({ met }: { met: boolean | null }) {
  const { t } = useApp();
  if (met === null) return <Badge>{t.notEnoughData}</Badge>;
  return met ? (
    <Badge tone="good" dot>
      {t.targetMet}
    </Badge>
  ) : (
    <Badge tone="warning" dot>
      {t.targetMissed}
    </Badge>
  );
}

// Jauge avec le repère de l'objectif.
function Meter({ value, target, label }: { value: number; target: number; label: string }) {
  const clamped = Math.min(1, Math.max(0, value));
  return (
    <div className="mt-4 space-y-1.5">
      <div className="relative h-2 rounded-full bg-indigo-100 dark:bg-indigo-950" aria-hidden="true">
        <div className="h-full rounded-full bg-brand" style={{ width: `${clamped * 100}%` }} />
        <div className="absolute -top-1 h-4 w-0.5 rounded bg-foreground/60" style={{ left: `${target * 100}%` }} />
      </div>
      <p className="text-xs text-muted">{label}</p>
    </div>
  );
}

function StatTile({ icon: Icon, label, value, help }: { icon: Icon; label: string; value: string; help: string }) {
  return (
    <Panel>
      <div className="flex items-center justify-between">
        <p className="text-sm font-medium text-muted">{label}</p>
        <Icon className="size-5 text-muted" />
      </div>
      <p className="mt-3 text-4xl font-semibold tabular-nums tracking-tight">{value}</p>
      <p className="mt-3 text-sm text-muted">{help}</p>
    </Panel>
  );
}

function RecentIncidents({
  data,
  error,
  onRetry,
  className,
}: {
  data: [Schemas["Incident"][], Schemas["Pipeline"][]] | null;
  error: string | null;
  onRetry: () => void;
  className?: string;
}) {
  const { t, locale } = useApp();
  let body: ReactNode;
  if (error && !data) body = <ErrorBox message={error} onRetry={onRetry} />;
  else if (!data)
    body = (
      <div className="space-y-3">
        {[0, 1, 2, 3].map((i) => (
          <Skeleton key={i} className="h-12" />
        ))}
      </div>
    );
  else {
    const [incidents, pipelines] = data;
    const names = new Map(pipelines.map((p) => [p.id, p.name]));
    body =
      incidents.length === 0 ? (
        <EmptyState icon={CheckIcon} title={t.noIncidents}>
          {t.noIncidentsHelp}
        </EmptyState>
      ) : (
        <ul className="-mx-2 divide-y">
          {incidents.map((incident) => (
            <li key={incident.id}>
              <Link
                href={`/incidents/${incident.id}`}
                className="flex items-center gap-4 rounded-lg px-2 py-3 transition-colors hover:bg-surface-muted"
              >
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="truncate text-sm font-medium">
                      {names.get(incident.pipeline_id) ?? t.notAvailable}
                    </span>
                    <StatusBadge status={incident.status} />
                    {incident.category && <Badge>{incident.category}</Badge>}
                  </div>
                  <p className="truncate font-mono text-xs text-muted">{incident.error_message}</p>
                </div>
                <div className="hidden shrink-0 text-right text-xs text-muted sm:block">
                  <p>{timeAgo(incident.created_at, intlLocale(locale))}</p>
                  {incident.occurrences > 1 && (
                    <p>{t.occurrencesCount.replace("{n}", String(incident.occurrences))}</p>
                  )}
                </div>
                <ArrowRightIcon className="size-4 shrink-0 text-muted" />
              </Link>
            </li>
          ))}
        </ul>
      );
  }
  return (
    <Panel
      className={className}
      title={t.recentIncidents}
      action={<TextLink href="/incidents">{t.seeAll}</TextLink>}
    >
      {body}
    </Panel>
  );
}

const ORIGIN_KEYS: Record<(typeof ORIGINS)[number], keyof Messages> = {
  rule: "originRule",
  memory: "originMemory",
  llm: "originLlm",
};

function FixesPanel({ data, periodLabel }: { data: Dashboard; periodLabel: string }) {
  const { t, locale } = useApp();
  const money = new Intl.NumberFormat(intlLocale(locale), { style: "currency", currency: "USD" });
  return (
    <Panel title={t.fixOrigins} description={periodLabel}>
      <BarList
        items={ORIGINS.map((origin) => ({
          key: origin,
          label: t[ORIGIN_KEYS[origin]],
          value: data.fixes_by_origin[origin] ?? 0,
        }))}
      />
      <dl className="mt-5 grid grid-cols-2 gap-3 border-t pt-4">
        <div>
          <dt className="flex items-center gap-1.5 text-xs text-muted">
            <WrenchIcon className="size-3.5" />
            {t.appliedFixes}
          </dt>
          <dd className="mt-1 text-xl font-semibold tabular-nums">{data.applied_fixes}</dd>
        </div>
        <div>
          <dt className="flex items-center gap-1.5 text-xs text-muted">
            <SparkIcon className="size-3.5" />
            {t.llmCost}
          </dt>
          <dd className="mt-1 text-xl font-semibold tabular-nums">{money.format(data.llm_cost ?? 0)}</dd>
          <dd className="text-xs text-muted">{t.llmCallsCount.replace("{n}", String(data.llm_calls))}</dd>
        </div>
      </dl>
    </Panel>
  );
}

// Premiers pas d'un tenant qui n'a encore reçu aucun échec.
function Onboarding() {
  const { t } = useApp();
  const steps: { icon: Icon; title: string; text: string; href: string }[] = [
    { icon: PlugIcon, title: t.onboardingRepo, text: t.onboardingRepoHelp, href: "/integrations" },
    { icon: IncidentIcon, title: t.onboardingSource, text: t.onboardingSourceHelp, href: "/integrations" },
    { icon: ValidationIcon, title: t.onboardingTeam, text: t.onboardingTeamHelp, href: "/admin" },
  ];
  return (
    <section className="rounded-xl border bg-gradient-to-br from-brand-soft to-surface p-5 shadow-sm">
      <h2 className="text-base font-semibold">{t.onboardingTitle}</h2>
      <p className="mt-1 text-sm text-muted">{t.onboardingIntro}</p>
      <ol className="mt-4 grid gap-3 md:grid-cols-3">
        {steps.map(({ icon: StepIcon, title, text, href }, index) => (
          <li key={title}>
            <Link
              href={href}
              className="flex h-full gap-3 rounded-lg border bg-surface p-4 transition-shadow hover:shadow-md"
            >
              <span className="grid size-8 shrink-0 place-items-center rounded-full bg-brand-soft text-sm font-semibold text-brand-ink">
                {index + 1}
              </span>
              <span className="space-y-1">
                <span className="flex items-center gap-1.5 text-sm font-medium">
                  <StepIcon className="size-4 text-muted" />
                  {title}
                </span>
                <span className="block text-sm text-muted">{text}</span>
              </span>
            </Link>
          </li>
        ))}
      </ol>
    </section>
  );
}

function DashboardSkeleton() {
  const { t } = useApp();
  return (
    <div className="space-y-6" role="status" aria-label={t.loading}>
      <div className="grid gap-4 md:grid-cols-3">
        {[0, 1, 2].map((i) => (
          <Skeleton key={i} className="h-36 rounded-xl" />
        ))}
      </div>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <Skeleton key={i} className="h-36 rounded-xl" />
        ))}
      </div>
      <div className="grid gap-6 xl:grid-cols-3">
        <Skeleton className="h-72 rounded-xl xl:col-span-2" />
        <Skeleton className="h-72 rounded-xl" />
      </div>
    </div>
  );
}
