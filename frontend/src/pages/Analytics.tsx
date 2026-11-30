import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Database, FileBarChart, Plus, Sparkles, Trash2, Upload } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { BreakdownBars, Sparkline, TrendChart } from "@/components/charts/charts";
import { RequireRole } from "@/components/layout/AppShell";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Select } from "@/components/ui/form";
import { Callout, EmptyState, ErrorState, LoadingBlock, PageHeader, Skeleton, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/misc";
import { StatTile } from "@/components/ui/stat";
import { Table, Td, Th, Tr } from "@/components/ui/table";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import type { KPIValue, Metric } from "@/lib/types";
import { cn, daysAgo, fmtDuration, fmtMinutes, fmtMoney, fmtNumber, fmtRelative, isoDay, titleCase } from "@/lib/utils";

type CatalogItem = { key: string; label: string; description: string; unit: string; kind: string; timeseries: boolean; higher_is_better: boolean };

function useRange() {
  const [preset, setPreset] = useState("30");
  const [custom, setCustom] = useState({ start: daysAgo(30), end: isoDay(new Date()) });
  const range = preset === "custom" ? custom : { start: daysAgo(Number(preset)), end: isoDay(new Date()) };
  const control = (
    <div className="flex flex-wrap items-center gap-2">
      <Select value={preset} onChange={(e) => setPreset(e.target.value)} className="w-40" aria-label="Date range">
        <option value="7">Last 7 days</option>
        <option value="30">Last 30 days</option>
        <option value="90">Last 90 days</option>
        <option value="365">Last 12 months</option>
        <option value="custom">Custom range</option>
      </Select>
      {preset === "custom" && (
        <>
          <Input type="date" value={custom.start} max={custom.end} onChange={(e) => setCustom({ ...custom, start: e.target.value })} className="w-40" aria-label="Start date" />
          <span className="text-muted">→</span>
          <Input type="date" value={custom.end} min={custom.start} onChange={(e) => setCustom({ ...custom, end: e.target.value })} className="w-40" aria-label="End date" />
        </>
      )}
    </div>
  );
  return { range, control };
}

function formatMetric(m: Metric | undefined): string {
  if (!m) return "—";
  if (m.value === null || m.value === undefined) return "—";
  if (m.unit === "%") return `${m.value}%`;
  if (m.unit === "minutes") return fmtMinutes(m.value);
  if (m.unit === "seconds") return fmtDuration(m.value);
  if (m.unit === "hours") return m.value < 1 ? `${Math.round(m.value * 60)} min` : `${fmtNumber(m.value, 1)} h`;
  if (m.metric === "invoice_value_processed") return fmtMoney(m.value, m.unit);
  return fmtNumber(m.value, 2);
}

export function AnalyticsPage() {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") ?? "overview";
  const { range, control } = useRange();
  return (
    <>
      <PageHeader title="Business Intelligence" description="Operational analytics computed from real platform data, custom KPIs on your business datasets, anomaly detection and AI-written reports." actions={control} />
      <Tabs value={tab} onValueChange={(v) => setParams({ tab: v })}>
        <TabsList>
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="performance">Performance</TabsTrigger>
          <TabsTrigger value="kpis">KPIs</TabsTrigger>
          <TabsTrigger value="datasets">Datasets</TabsTrigger>
          <TabsTrigger value="reports">Reports</TabsTrigger>
        </TabsList>
        <TabsContent value="overview">
          <Overview range={range} />
        </TabsContent>
        <TabsContent value="performance">
          <Performance range={range} />
        </TabsContent>
        <TabsContent value="kpis">
          <KPIs range={range} />
        </TabsContent>
        <TabsContent value="datasets">
          <Datasets />
        </TabsContent>
        <TabsContent value="reports">
          <Reports range={range} />
        </TabsContent>
      </Tabs>
    </>
  );
}

const TILES: { key: string; goodWhenUp?: boolean }[] = [
  { key: "emails_received" },
  { key: "documents_processed" },
  { key: "workflow_executions" },
  { key: "workflow_success_rate" },
  { key: "agent_runs" },
  { key: "agent_success_rate" },
  { key: "approvals_requested" },
  { key: "avg_approval_hours", goodWhenUp: false },
  { key: "tasks_completed" },
  { key: "invoice_value_processed" },
  { key: "tokens_used", goodWhenUp: false },
  { key: "time_saved_minutes" },
];

function Overview({ range }: { range: { start: string; end: string } }) {
  const catalog = useQuery({ queryKey: ["analytics", "catalog"], queryFn: () => api<CatalogItem[]>("/analytics/catalog") });
  const overview = useQuery({ queryKey: ["analytics", "overview", range], queryFn: () => api<{ metrics: Record<string, Metric> }>("/analytics/overview", { query: range }) });
  const [selected, setSelected] = useState<string[]>(["emails_received", "agent_runs", "workflow_executions"]);
  const series = useQuery({
    queryKey: ["analytics", "ts", range, selected],
    queryFn: () => api<{ series: Record<string, { date: string; value: number }[]> }>("/analytics/timeseries", { query: { ...range, metric: selected } }),
    enabled: selected.length > 0,
  });
  const anomalies = useQuery({ queryKey: ["analytics", "anomalies", range.end], queryFn: () => api<any[]>("/analytics/anomalies", { query: { end: range.end } }) });
  const byCat = useQuery({ queryKey: ["analytics", "bd", "emails_by_category", range], queryFn: () => api<Metric>("/analytics/breakdown", { query: { ...range, metric: "emails_by_category" } }) });
  const byStatus = useQuery({ queryKey: ["analytics", "bd", "executions_by_status", range], queryFn: () => api<Metric>("/analytics/breakdown", { query: { ...range, metric: "executions_by_status" } }) });
  const chartData = useMemo(() => {
    if (!series.data) return [];
    const keys = Object.keys(series.data.series);
    const first = series.data.series[keys[0]] ?? [];
    return first.map((p, i) => Object.fromEntries([["date", p.date], ...keys.map((k) => [k, series.data!.series[k][i]?.value ?? 0])]));
  }, [series.data]);
  const tsMetrics = catalog.data?.filter((m) => m.timeseries) ?? [];
  const labels = Object.fromEntries((catalog.data ?? []).map((m) => [m.key, m.label]));
  const m = overview.data?.metrics;

  return (
    <div className="space-y-4">
      {!!anomalies.data?.length && (
        <Callout tone="warn" title={`${anomalies.data.length} unusual value${anomalies.data.length > 1 ? "s" : ""} on the last day compared with recent history`}>
          <ul className="mt-1 space-y-0.5">
            {anomalies.data.map((a, i) => (
              <li key={i} className="flex items-center gap-1.5">
                <AlertTriangle className="h-3.5 w-3.5 text-warn" />
                {a.label}: {a.value} on {a.date} (typical ≈ {a.expected}, robust z = {a.z_score}){a.bad ? "" : " — favourable"}
              </li>
            ))}
          </ul>
        </Callout>
      )}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-6">
        {TILES.map((t) =>
          !m ? (
            <Skeleton key={t.key} className="h-28 rounded-xl" />
          ) : (
            <StatTile
              key={t.key}
              label={m[t.key]?.label ?? t.key}
              value={formatMetric(m[t.key])}
              change={m[t.key]?.change_pct}
              goodWhenUp={t.goodWhenUp ?? catalog.data?.find((c) => c.key === t.key)?.higher_is_better ?? true}
              hint={m[t.key]?.description}
              sub={m[t.key]?.estimate ? "Estimate" : m[t.key]?.note ?? (m[t.key]?.previous !== undefined && m[t.key]?.previous !== null ? `Previous period: ${fmtNumber(m[t.key]?.previous as number, 2)}` : "vs previous period")}
            />
          ),
        )}
      </div>
      <Card>
        <CardHeader
          title="Trends"
          description="Daily values. Choose up to four metrics with the same kind of scale."
          actions={
            <Select
              value=""
              onChange={(e) => e.target.value && !selected.includes(e.target.value) && setSelected([...selected, e.target.value].slice(-4))}
              className="w-56"
              aria-label="Add metric"
            >
              <option value="">Add metric…</option>
              {tsMetrics.map((x) => (
                <option key={x.key} value={x.key}>
                  {x.label}
                </option>
              ))}
            </Select>
          }
        />
        <CardBody>
          <div className="mb-3 flex flex-wrap gap-1.5">
            {selected.map((k) => (
              <button key={k} onClick={() => setSelected(selected.filter((s) => s !== k))} className="rounded-md border border-border px-2 py-0.5 text-xs text-muted hover:border-bad hover:text-bad" title="Remove">
                {labels[k] ?? k} ×
              </button>
            ))}
          </div>
          {series.isError ? <ErrorState error={series.error} /> : <TrendChart data={chartData} series={selected.map((k) => ({ key: k, label: labels[k] ?? k }))} height={280} />}
        </CardBody>
      </Card>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Emails by category" />
          <CardBody>
            <BreakdownBars data={Object.entries(byCat.data?.breakdown ?? {}).map(([label, value]) => ({ label: titleCase(label), value: value as number }))} />
          </CardBody>
        </Card>
        <Card>
          <CardHeader title="Workflow executions by status" />
          <CardBody>
            <BreakdownBars data={Object.entries(byStatus.data?.breakdown ?? {}).map(([label, value]) => ({ label: titleCase(label), value: value as number }))} />
          </CardBody>
        </Card>
      </div>
    </div>
  );
}

function Performance({ range }: { range: { start: string; end: string } }) {
  const navigate = useNavigate();
  const wf = useQuery({ queryKey: ["analytics", "workflows", range], queryFn: () => api<any[]>("/analytics/workflows", { query: range }) });
  const ag = useQuery({ queryKey: ["analytics", "agents", range], queryFn: () => api<any[]>("/analytics/agents", { query: range }) });
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader title="Workflow performance" />
        {wf.isLoading ? <LoadingBlock /> : !wf.data?.length ? <EmptyState title="No executions in this period" /> : (
          <Table>
            <thead>
              <tr>
                <Th>Workflow</Th>
                <Th className="text-right">Executions</Th>
                <Th className="text-right">Successful</Th>
                <Th className="text-right">Failed</Th>
                <Th className="text-right">Success rate</Th>
                <Th className="text-right">Avg duration</Th>
                <Th className="text-right">Last execution</Th>
              </tr>
            </thead>
            <tbody>
              {wf.data.map((w) => (
                <Tr key={w.workflow_id} onClick={() => navigate(`/workflows?tab=executions`)}>
                  <Td className="font-medium">{w.name}</Td>
                  <Td className="text-right tabular">{w.executions}</Td>
                  <Td className="text-right tabular">{w.success}</Td>
                  <Td className={cn("text-right tabular", w.failed && "text-bad")}>{w.failed}</Td>
                  <Td className="text-right tabular">{w.success_rate !== null ? `${w.success_rate}%` : "—"}</Td>
                  <Td className="text-right tabular">{fmtDuration(w.avg_duration_seconds)}</Td>
                  <Td className="text-right text-muted">{fmtRelative(w.last_execution_at)}</Td>
                </Tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
      <Card>
        <CardHeader title="AI agent performance" />
        {ag.isLoading ? <LoadingBlock /> : !ag.data?.length ? <EmptyState title="No agent runs in this period" /> : (
          <Table>
            <thead>
              <tr>
                <Th>Agent</Th>
                <Th className="text-right">Runs</Th>
                <Th className="text-right">Completed</Th>
                <Th className="text-right">Failed</Th>
                <Th className="text-right">Awaiting approval</Th>
                <Th className="text-right">Success rate</Th>
                <Th className="text-right">Avg duration</Th>
                <Th className="text-right">Avg steps</Th>
                <Th className="text-right">Tokens</Th>
              </tr>
            </thead>
            <tbody>
              {ag.data.map((a) => (
                <Tr key={a.agent_id} onClick={() => navigate(`/agents/${a.agent_id}`)}>
                  <Td className="font-medium">{a.name}</Td>
                  <Td className="text-right tabular">{a.runs}</Td>
                  <Td className="text-right tabular">{a.completed}</Td>
                  <Td className={cn("text-right tabular", a.failed && "text-bad")}>{a.failed}</Td>
                  <Td className="text-right tabular">{a.awaiting_approval}</Td>
                  <Td className="text-right tabular">{a.success_rate !== null ? `${a.success_rate}%` : "—"}</Td>
                  <Td className="text-right tabular">{fmtDuration(a.avg_duration_seconds)}</Td>
                  <Td className="text-right tabular">{a.avg_steps}</Td>
                  <Td className="text-right tabular">{fmtNumber(a.tokens)}</Td>
                </Tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
    </div>
  );
}

type Dataset = { id: string; name: string; description: string; columns: { name: string; type: string }[]; date_column: string | null; row_count: number; first_date: string | null; last_date: string | null; created_at: string };

function KPIs({ range }: { range: { start: string; end: string } }) {
  const kpis = useQuery({ queryKey: ["kpis", range], queryFn: () => api<KPIValue[]>("/kpis", { query: range }) });
  const catalog = useQuery({ queryKey: ["analytics", "catalog"], queryFn: () => api<CatalogItem[]>("/analytics/catalog") });
  const datasets = useQuery({ queryKey: ["datasets"], queryFn: () => api<Dataset[]>("/datasets") });
  const empty = { name: "", description: "", source: "metric", metric: "", dataset_id: "", column: "", aggregation: "sum", unit: "", target: "", direction: "up" };
  const [form, setForm] = useState(empty);
  const [open, setOpen] = useState(false);
  const create = useAction(
    () => api("/kpis", { method: "POST", body: { ...form, target: form.target === "" ? null : Number(form.target), metric: form.metric || null, dataset_id: form.dataset_id || null, column: form.column || null } }),
    { success: "KPI created", invalidate: [["kpis"], ["dashboard"]], onSuccess: () => (setOpen(false), setForm(empty)) },
  );
  const remove = useAction((id: string) => api(`/kpis/${id}`, { method: "DELETE" }), { success: "KPI deleted", invalidate: [["kpis"], ["dashboard"]] });
  const ds = datasets.data?.find((d) => d.id === form.dataset_id);
  return (
    <>
      <div className="mb-4 flex justify-end">
        <RequireRole role="manager">
          <Button variant="primary" onClick={() => setOpen(true)}>
            <Plus className="h-4 w-4" /> New KPI
          </Button>
        </RequireRole>
      </div>
      {kpis.isLoading ? (
        <LoadingBlock />
      ) : !kpis.data?.length ? (
        <Card>
          <EmptyState title="No KPIs yet" description="Track a platform metric (e.g. agent success rate) or aggregate a column from your own business dataset (e.g. daily revenue) against a target." />
        </Card>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {kpis.data.map((k) => (
            <Card key={k.id} className="p-4">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="text-[13px] font-medium">{k.name}</div>
                  <div className="text-xs text-muted">{k.source === "metric" ? `Metric: ${k.metric}` : `${titleCase(k.aggregation)} of ${k.column ?? "rows"}`}</div>
                </div>
                <RequireRole role="manager">
                  <Button size="icon" variant="ghost" aria-label="Delete KPI" onClick={() => confirm(`Delete KPI "${k.name}"?`) && remove.mutate(k.id)}>
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </RequireRole>
              </div>
              {k.error ? (
                <p className="mt-3 text-[13px] text-bad">{k.error}</p>
              ) : (
                <>
                  <div className="mt-2 flex items-baseline gap-2">
                    <span className="text-2xl font-semibold tracking-tight">{fmtNumber(k.value, 2)}</span>
                    <span className="text-xs text-muted">{k.unit}</span>
                    {k.change_pct !== null && <span className={cn("text-xs tabular", (k.change_pct >= 0) === (k.direction === "up") ? "text-good" : "text-bad")}>{k.change_pct >= 0 ? "▲" : "▼"} {Math.abs(k.change_pct)}%</span>}
                  </div>
                  <Sparkline data={k.series} height={48} />
                  <div className="mt-1 flex justify-between text-[11px] text-muted">
                    <span>Previous: {fmtNumber(k.previous, 2)}</span>
                    {k.target !== null && <span className={k.on_target ? "text-good" : "text-warn"}>{k.on_target ? "✓ On target" : "Below target"} ({k.direction === "up" ? "≥" : "≤"} {fmtNumber(k.target, 2)})</span>}
                  </div>
                </>
              )}
            </Card>
          ))}
        </div>
      )}
      <Dialog
        open={open}
        onOpenChange={setOpen}
        title="New KPI"
        size="lg"
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" loading={create.isPending} disabled={!form.name || (form.source === "metric" ? !form.metric : !form.dataset_id)} onClick={() => create.mutate()}>
              Create KPI
            </Button>
          </>
        }
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" className="sm:col-span-2">
            <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </Field>
          <Field label="Source">
            <Select value={form.source} onChange={(e) => setForm({ ...form, source: e.target.value })}>
              <option value="metric">Platform metric</option>
              <option value="dataset">Business dataset</option>
            </Select>
          </Field>
          {form.source === "metric" ? (
            <Field label="Metric">
              <Select value={form.metric} onChange={(e) => setForm({ ...form, metric: e.target.value, unit: catalog.data?.find((c) => c.key === e.target.value)?.unit ?? "" })}>
                <option value="">Select…</option>
                {catalog.data?.filter((c) => c.kind !== "breakdown").map((c) => (
                  <option key={c.key} value={c.key}>
                    {c.label}
                  </option>
                ))}
              </Select>
            </Field>
          ) : (
            <>
              <Field label="Dataset">
                <Select value={form.dataset_id} onChange={(e) => setForm({ ...form, dataset_id: e.target.value, column: "" })}>
                  <option value="">Select…</option>
                  {datasets.data?.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Aggregation">
                <Select value={form.aggregation} onChange={(e) => setForm({ ...form, aggregation: e.target.value })}>
                  {["sum", "avg", "min", "max", "count"].map((a) => (
                    <option key={a} value={a}>
                      {titleCase(a)}
                    </option>
                  ))}
                </Select>
              </Field>
              {form.aggregation !== "count" && (
                <Field label="Numeric column">
                  <Select value={form.column} onChange={(e) => setForm({ ...form, column: e.target.value })}>
                    <option value="">Select…</option>
                    {ds?.columns.filter((c) => c.type === "number").map((c) => (
                      <option key={c.name} value={c.name}>
                        {c.name}
                      </option>
                    ))}
                  </Select>
                </Field>
              )}
            </>
          )}
          <Field label="Unit">
            <Input value={form.unit} onChange={(e) => setForm({ ...form, unit: e.target.value })} placeholder="e.g. EUR, orders" />
          </Field>
          <Field label="Target (optional)">
            <Input type="number" value={form.target} onChange={(e) => setForm({ ...form, target: e.target.value })} />
          </Field>
          <Field label="Better when">
            <Select value={form.direction} onChange={(e) => setForm({ ...form, direction: e.target.value })}>
              <option value="up">Higher</option>
              <option value="down">Lower</option>
            </Select>
          </Field>
        </div>
      </Dialog>
    </>
  );
}

function Datasets() {
  const datasets = useQuery({ queryKey: ["datasets"], queryFn: () => api<Dataset[]>("/datasets") });
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const detail = useQuery({ queryKey: ["datasets", preview], queryFn: () => api<Dataset & { preview: Record<string, unknown>[] }>(`/datasets/${preview}`), enabled: !!preview });
  const upload = useAction(
    () => {
      const form = new FormData();
      form.append("file", file!);
      form.append("name", name);
      form.append("description", description);
      return api<Dataset>("/datasets", { method: "POST", form });
    },
    { success: (d) => `Imported ${d.row_count} rows`, invalidate: [["datasets"]], onSuccess: () => (setOpen(false), setName(""), setFile(null)) },
  );
  const remove = useAction((id: string) => api(`/datasets/${id}`, { method: "DELETE" }), { success: "Dataset deleted", invalidate: [["datasets"], ["kpis"]] });
  return (
    <>
      <Callout title="Bring your own business data">
        Upload CSV exports (sales, tickets, inventory…). Column types and the date column are detected automatically. KPIs and the Reporting Agent can aggregate them — agents only get whitelisted aggregations, never raw SQL.
      </Callout>
      <div className="my-4 flex justify-end">
        <RequireRole role="operator">
          <Button variant="primary" onClick={() => setOpen(true)}>
            <Upload className="h-4 w-4" /> Upload CSV
          </Button>
        </RequireRole>
      </div>
      <Card>
        {datasets.isLoading ? <LoadingBlock /> : !datasets.data?.length ? <EmptyState icon={<Database className="h-5 w-5" />} title="No datasets" /> : (
          <Table>
            <thead>
              <tr>
                <Th>Dataset</Th>
                <Th>Columns</Th>
                <Th className="text-right">Rows</Th>
                <Th>Date range</Th>
                <Th />
              </tr>
            </thead>
            <tbody>
              {datasets.data.map((d) => (
                <Tr key={d.id} onClick={() => setPreview(d.id)}>
                  <Td>
                    <div className="font-medium">{d.name}</div>
                    <div className="text-xs text-muted">{d.description}</div>
                  </Td>
                  <Td>
                    <div className="flex flex-wrap gap-1">
                      {d.columns.map((c) => (
                        <Badge key={c.name} tone={c.type === "number" ? "accent" : "neutral"}>
                          {c.name}: {c.type}
                        </Badge>
                      ))}
                    </div>
                  </Td>
                  <Td className="text-right tabular">{fmtNumber(d.row_count)}</Td>
                  <Td className="whitespace-nowrap text-muted">{d.first_date ? `${d.first_date.slice(0, 10)} → ${d.last_date?.slice(0, 10)}` : "No date column"}</Td>
                  <Td className="text-right" onClick={(e) => e.stopPropagation()}>
                    <RequireRole role="manager">
                      <Button size="icon" variant="ghost" aria-label="Delete dataset" onClick={() => confirm(`Delete dataset "${d.name}"? KPIs using it will stop working.`) && remove.mutate(d.id)}>
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </RequireRole>
                  </Td>
                </Tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
      <Dialog
        open={open}
        onOpenChange={setOpen}
        title="Upload dataset"
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" disabled={!file || name.length < 2} loading={upload.isPending} onClick={() => upload.mutate()}>
              Import
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <Field label="Name">
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Daily sales" />
          </Field>
          <Field label="Description">
            <Input value={description} onChange={(e) => setDescription(e.target.value)} />
          </Field>
          <Field label="CSV file" hint="First row must contain column names. Comma, semicolon or tab separated.">
            <input type="file" accept=".csv,text/csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} className="text-[13px]" />
          </Field>
        </div>
      </Dialog>
      <Dialog open={!!preview} onOpenChange={(o) => !o && setPreview(null)} title={detail.data?.name ?? "Dataset"} description="Most recent rows" size="xl">
        {detail.isLoading ? <LoadingBlock /> : detail.data && (
          <Table>
            <thead>
              <tr>{detail.data.columns.map((c) => <Th key={c.name}>{c.name}</Th>)}</tr>
            </thead>
            <tbody>
              {detail.data.preview.map((row, i) => (
                <Tr key={i}>{detail.data!.columns.map((c) => <Td key={c.name} className="tabular">{String(row[c.name] ?? "")}</Td>)}</Tr>
              ))}
            </tbody>
          </Table>
        )}
      </Dialog>
    </>
  );
}

type ReportItem = { id: string; title: string; period_start: string; period_end: string; status: string; source: string; created_at: string; narrative: string | null };

function Reports({ range }: { range: { start: string; end: string } }) {
  const navigate = useNavigate();
  const reports = useQuery({ queryKey: ["reports"], queryFn: () => api<ReportItem[]>("/reports"), refetchInterval: (q) => (q.state.data?.some((r) => r.status === "pending") ? 4000 : false) });
  const generate = useAction(() => api<ReportItem>("/reports/generate", { method: "POST", body: range }), {
    success: "The Reporting Agent is writing the report",
    invalidate: [["reports"]],
    onSuccess: (r) => navigate(`/analytics/reports/${r.id}`),
  });
  return (
    <>
      <div className="mb-4 flex items-center justify-between gap-3">
        <p className="text-[13px] text-muted">
          Reports combine a deterministic metric snapshot (current vs previous period) with a narrative by the Reporting Agent. The n8n "Scheduled Business Report" workflow also emails one every weekday.
        </p>
        <RequireRole role="operator">
          <Button variant="primary" loading={generate.isPending} onClick={() => generate.mutate()}>
            <Sparkles className="h-4 w-4" /> Generate for {range.start} → {range.end}
          </Button>
        </RequireRole>
      </div>
      <Card>
        {reports.isLoading ? <LoadingBlock /> : !reports.data?.length ? <EmptyState icon={<FileBarChart className="h-5 w-5" />} title="No reports yet" /> : (
          <Table>
            <thead>
              <tr>
                <Th>Report</Th>
                <Th>Source</Th>
                <Th>Status</Th>
                <Th className="text-right">Created</Th>
              </tr>
            </thead>
            <tbody>
              {reports.data.map((r) => (
                <Tr key={r.id} onClick={() => navigate(`/analytics/reports/${r.id}`)}>
                  <Td>
                    <Link to={`/analytics/reports/${r.id}`} className="font-medium hover:underline">
                      {r.title}
                    </Link>
                    <div className="line-clamp-1 max-w-2xl text-xs text-muted">{r.narrative}</div>
                  </Td>
                  <Td>{titleCase(r.source)}</Td>
                  <Td>
                    <StatusBadge status={r.status} />
                  </Td>
                  <Td className="text-right whitespace-nowrap text-muted">{fmtRelative(r.created_at)}</Td>
                </Tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
    </>
  );
}
