/**
 * Chart primitives (Recharts) following the data-viz method:
 * - categorical colors in fixed slot order (--chart-1..8), never cycled; status colors only for status
 * - 2px lines, thin bars with 4px rounded data-ends, 2px surface gaps, recessive grid/axes
 * - crosshair tooltip on line/area, per-mark tooltip on bars; legend whenever >= 2 series
 * - text uses text tokens, never the series color
 */
import type { ReactNode } from "react";
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { fmtNumber, shortDate } from "@/lib/utils";

export const SERIES = ["var(--chart-1)", "var(--chart-2)", "var(--chart-3)", "var(--chart-4)", "var(--chart-5)", "var(--chart-6)", "var(--chart-7)", "var(--chart-8)"];
export const STATUS_COLORS = { good: "var(--chart-good)", critical: "var(--chart-critical)" };

export type SeriesDef = { key: string; label: string; color?: string };

const axisProps = {
  tick: { fill: "var(--chart-ink)", fontSize: 11 },
  tickLine: false,
  axisLine: { stroke: "var(--chart-axis)" },
} as const;

function ChartTooltip({ active, payload, label, series, formatter }: any) {
  if (!active || !payload?.length) return null;
  return (
    <div className="min-w-36 rounded-lg border border-border bg-surface px-3 py-2 text-xs shadow-lg">
      <div className="mb-1.5 font-medium text-fg">{typeof label === "string" && /^\d{4}-\d{2}-\d{2}/.test(label) ? shortDate(label) : label}</div>
      {payload.map((p: any) => {
        const def = series?.find((s: SeriesDef) => s.key === p.dataKey);
        return (
          <div key={p.dataKey} className="flex items-center justify-between gap-4 py-0.5">
            <span className="flex items-center gap-1.5 text-muted">
              <span className="h-2 w-2 rounded-full" style={{ background: p.color ?? p.payload?.fill }} />
              {def?.label ?? p.name}
            </span>
            <span className="tabular font-medium text-fg">{formatter ? formatter(p.value) : fmtNumber(p.value, 2)}</span>
          </div>
        );
      })}
    </div>
  );
}

export function Legend({ series }: { series: SeriesDef[] }) {
  if (series.length < 2) return null;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted" role="list">
      {series.map((s, i) => (
        <span key={s.key} className="flex items-center gap-1.5" role="listitem">
          <span className="h-2 w-2 rounded-sm" style={{ background: s.color ?? SERIES[i] }} />
          {s.label}
        </span>
      ))}
    </div>
  );
}

function NoData({ height, children }: { height: number; children?: ReactNode }) {
  return (
    <div className="flex items-center justify-center rounded-lg border border-dashed border-border text-[13px] text-muted" style={{ height }}>
      {children ?? "No data for this period yet"}
    </div>
  );
}

export function TrendChart({
  data,
  series,
  height = 240,
  area = false,
  formatter,
  stacked = false,
}: {
  data: Record<string, any>[];
  series: SeriesDef[];
  height?: number;
  area?: boolean;
  stacked?: boolean;
  formatter?: (v: number) => string;
}) {
  const hasData = data.some((d) => series.some((s) => (d[s.key] ?? 0) !== 0));
  if (!hasData) return <NoData height={height} />;
  const colored = series.map((s, i) => ({ ...s, color: s.color ?? SERIES[i] }));
  const common = { data, margin: { top: 8, right: 8, left: -12, bottom: 0 } };
  const xAxis = <XAxis dataKey="date" tickFormatter={shortDate} minTickGap={24} {...axisProps} />;
  const yAxis = <YAxis allowDecimals={false} width={44} tickFormatter={(v) => fmtNumber(v)} {...axisProps} axisLine={false} />;
  const grid = <CartesianGrid vertical={false} stroke="var(--chart-grid)" />;
  const tooltip = <Tooltip cursor={{ stroke: "var(--chart-axis)", strokeWidth: 1 }} content={<ChartTooltip series={colored} formatter={formatter} />} />;
  return (
    <div className="space-y-3">
      <Legend series={colored} />
      <div style={{ height }} role="img" aria-label={`Trend of ${colored.map((s) => s.label).join(", ")}`}>
        <ResponsiveContainer width="100%" height="100%">
          {area ? (
            <AreaChart {...common}>
              {grid}
              {xAxis}
              {yAxis}
              {tooltip}
              {colored.map((s) => (
                <Area key={s.key} type="monotone" dataKey={s.key} stackId={stacked ? "a" : undefined} stroke={s.color} strokeWidth={2} fill={s.color} fillOpacity={0.12} dot={false} activeDot={{ r: 4, strokeWidth: 2, stroke: "var(--surface)" }} isAnimationActive={false} />
              ))}
            </AreaChart>
          ) : (
            <LineChart {...common}>
              {grid}
              {xAxis}
              {yAxis}
              {tooltip}
              {colored.map((s) => (
                <Line key={s.key} type="monotone" dataKey={s.key} stroke={s.color} strokeWidth={2} dot={false} activeDot={{ r: 4, strokeWidth: 2, stroke: "var(--surface)" }} isAnimationActive={false} />
              ))}
            </LineChart>
          )}
        </ResponsiveContainer>
      </div>
    </div>
  );
}

/** Daily bars stacked by status (success/failed) — status colors with labelled legend. */
export function StatusBars({ data, height = 240 }: { data: { date: string; success: number; failed: number }[]; height?: number }) {
  const series: SeriesDef[] = [
    { key: "success", label: "Successful", color: STATUS_COLORS.good },
    { key: "failed", label: "Failed", color: STATUS_COLORS.critical },
  ];
  if (!data.some((d) => d.success || d.failed)) return <NoData height={height}>No workflow executions in this period</NoData>;
  return (
    <div className="space-y-3">
      <Legend series={series} />
      <div style={{ height }} role="img" aria-label="Workflow executions per day by status">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} margin={{ top: 8, right: 8, left: -12, bottom: 0 }} barCategoryGap="30%">
            <CartesianGrid vertical={false} stroke="var(--chart-grid)" />
            <XAxis dataKey="date" tickFormatter={shortDate} minTickGap={24} {...axisProps} />
            <YAxis allowDecimals={false} width={44} {...axisProps} axisLine={false} />
            <Tooltip cursor={{ fill: "var(--surface-2)" }} content={<ChartTooltip series={series} formatter={(v: number) => fmtNumber(v)} />} />
            <Bar dataKey="success" stackId="s" fill={STATUS_COLORS.good} stroke="var(--surface)" strokeWidth={1} maxBarSize={22} isAnimationActive={false} />
            <Bar dataKey="failed" stackId="s" fill={STATUS_COLORS.critical} stroke="var(--surface)" strokeWidth={1} radius={[4, 4, 0, 0]} maxBarSize={22} isAnimationActive={false} />
          </BarChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

/** Horizontal magnitude bars for a categorical breakdown (single series = one hue, direct labels). */
export function BreakdownBars({ data, height, formatter = (v: number) => fmtNumber(v) }: { data: { label: string; value: number }[]; height?: number; formatter?: (v: number) => string }) {
  const rows = [...data].sort((a, b) => b.value - a.value).slice(0, 8);
  if (!rows.length) return <NoData height={height ?? 160} />;
  const max = Math.max(...rows.map((r) => r.value), 1);
  return (
    <ul className="space-y-2.5" style={{ minHeight: height }}>
      {rows.map((r) => (
        <li key={r.label} className="group">
          <div className="mb-1 flex items-center justify-between text-[13px]">
            <span className="truncate text-fg">{r.label}</span>
            <span className="tabular text-muted">{formatter(r.value)}</span>
          </div>
          <div className="h-2 rounded-full bg-surface-2" title={`${r.label}: ${formatter(r.value)}`}>
            <div className="h-2 rounded-full" style={{ width: `${(100 * r.value) / max}%`, background: SERIES[0] }} />
          </div>
        </li>
      ))}
    </ul>
  );
}

export function Sparkline({ data, color = SERIES[0], height = 36 }: { data: { date: string; value: number | null }[]; color?: string; height?: number }) {
  if (data.length < 2 || !data.some((d) => d.value)) return <div style={{ height }} />;
  return (
    <div style={{ height }} aria-hidden>
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 2, right: 0, left: 0, bottom: 2 }}>
          <Area type="monotone" dataKey="value" stroke={color} strokeWidth={2} fill={color} fillOpacity={0.1} dot={false} isAnimationActive={false} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}

export function SimpleBars({ data, height = 200, formatter }: { data: { label: string; value: number }[]; height?: number; formatter?: (v: number) => string }) {
  if (!data.length) return <NoData height={height} />;
  return (
    <div style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 8, right: 8, left: -12, bottom: 0 }} barCategoryGap="35%">
          <CartesianGrid vertical={false} stroke="var(--chart-grid)" />
          <XAxis dataKey="label" {...axisProps} interval={0} tick={{ fill: "var(--chart-ink)", fontSize: 11 }} />
          <YAxis width={44} {...axisProps} axisLine={false} />
          <Tooltip cursor={{ fill: "var(--surface-2)" }} content={<ChartTooltip series={[{ key: "value", label: "Value" }]} formatter={formatter} />} />
          <Bar dataKey="value" radius={[4, 4, 0, 0]} maxBarSize={36} isAnimationActive={false}>
            {data.map((_, i) => (
              <Cell key={i} fill={SERIES[0]} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
