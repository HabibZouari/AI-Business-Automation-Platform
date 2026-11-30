import { useQuery } from "@tanstack/react-query";
import { Bot, CheckSquare, Clock, FileText, Inbox, ShieldCheck, Timer, Workflow } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { BreakdownBars, Sparkline, StatusBars, TrendChart } from "@/components/charts/charts";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Select } from "@/components/ui/form";
import { EmptyState, ErrorState, PageHeader, Skeleton } from "@/components/ui/misc";
import { StatTile } from "@/components/ui/stat";
import { Table, Td, Th, Tr } from "@/components/ui/table";
import { api } from "@/lib/api";
import type { KPIValue, Metric } from "@/lib/types";
import { cn, fmtDuration, fmtMinutes, fmtMoney, fmtNumber, fmtRelative, titleCase } from "@/lib/utils";

type Summary = {
  counters: Record<string, number | null>;
  time_saved: Metric;
  invoice_value: Metric;
  charts: {
    executions: { date: string; success: number; failed: number }[];
    activity: { date: string; agent_runs: number; emails: number; documents: number }[];
    emails_by_category: Record<string, number>;
    documents_by_type: Record<string, number>;
  };
  kpis: KPIValue[];
  agents: { agent_id: string; name: string; template: string; runs: number; completed: number; failed: number; success_rate: number | null; avg_duration_seconds: number | null; tokens: number }[];
};

type Activity = { id: string; kind: string; type: string; label: string; detail: string; source: string; at: string; payload: Record<string, any> };

const ACTIVITY_TONE: Record<string, string> = {
  failed: "bg-bad",
  "anomaly.detected": "bg-bad",
  "approval.requested": "bg-warn",
  completed: "bg-good",
  analyzed: "bg-good",
  processed: "bg-good",
};

function activityDot(type: string) {
  if (ACTIVITY_TONE[type]) return ACTIVITY_TONE[type];
  const suffix = type.split(".").pop() ?? "";
  return ACTIVITY_TONE[suffix] ?? "bg-accent";
}

function activityLink(a: Activity): string | undefined {
  const p = a.payload ?? {};
  if (p.email_id) return `/inbox/${p.email_id}`;
  if (p.document_id) return `/documents/${p.document_id}`;
  if (p.approval_id) return `/approvals/${p.approval_id}`;
  if (p.run_id) return `/runs/${p.run_id}`;
  if (p.execution_id && a.type.startsWith("workflow")) return `/workflows/executions/${p.execution_id}`;
  if (p.report_id) return `/analytics/reports/${p.report_id}`;
  if (p.task_id) return `/tasks`;
  return undefined;
}

export function DashboardPage() {
  const [days, setDays] = useState(30);
  const navigate = useNavigate();
  const summary = useQuery({ queryKey: ["dashboard", "summary", days], queryFn: () => api<Summary>("/dashboard/summary", { query: { days } }), refetchInterval: 60000 });
  const activity = useQuery({ queryKey: ["dashboard", "activity"], queryFn: () => api<Activity[]>("/dashboard/activity", { query: { limit: 25 } }), refetchInterval: 60000 });

  const s = summary.data;
  const c = s?.counters ?? {};
  const execTotal = (c.executions_success ?? 0) + (c.executions_failed ?? 0);

  return (
    <>
      <PageHeader
        title="Operations overview"
        description="Live view of AI agents, automation workflows, approvals and business activity."
        actions={
          <Select value={days} onChange={(e) => setDays(Number(e.target.value))} className="w-40" aria-label="Period">
            <option value={7}>Last 7 days</option>
            <option value={30}>Last 30 days</option>
            <option value={90}>Last 90 days</option>
          </Select>
        }
      />
      {summary.isError && (
        <Card>
          <ErrorState error={summary.error} onRetry={() => summary.refetch()} />
        </Card>
      )}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 min-[1800px]:grid-cols-8">
        {!s
          ? Array.from({ length: 8 }).map((_, i) => <Skeleton key={i} className="h-28 rounded-xl" />)
          : [
              <StatTile key="a" label="AI agents" value={fmtNumber(c.agents_enabled)} sub={`${c.agents_total} configured · ${c.agent_runs_active} running`} icon={<Bot className="h-4 w-4" />} to="/agents" />,
              <StatTile key="w" label="Active workflows" value={fmtNumber(c.workflows_active)} sub={`${c.workflows_total} synced from n8n`} icon={<Workflow className="h-4 w-4" />} to="/workflows" />,
              <StatTile key="es" label="Successful executions" value={fmtNumber(c.executions_success)} sub={c.workflow_success_rate !== null ? `${c.workflow_success_rate}% success rate` : "No finished executions"} to="/workflows?tab=executions" />,
              <StatTile key="ef" label="Failed executions" value={<span className={cn((c.executions_failed ?? 0) > 0 && "text-bad")}>{fmtNumber(c.executions_failed)}</span>} sub={`${c.executions_running} running now`} to="/workflows?tab=executions&status=error" />,
              <StatTile key="p" label="Pending approvals" value={<span className={cn((c.pending_approvals ?? 0) > 0 && "text-warn")}>{fmtNumber(c.pending_approvals)}</span>} sub="Waiting for a decision" icon={<ShieldCheck className="h-4 w-4" />} to="/approvals" />,
              <StatTile key="t" label="Tasks processed" value={fmtNumber(c.tasks_completed)} sub={`${c.tasks_created} created · ${c.open_tasks} open`} icon={<CheckSquare className="h-4 w-4" />} to="/tasks" />,
              <StatTile
                key="ts"
                label="Time saved"
                value={fmtMinutes(s.time_saved.value)}
                sub="Estimate"
                hint="Automated units × minutes-per-unit baselines configured in Settings. An estimate, not a measurement."
                icon={<Timer className="h-4 w-4" />}
              />,
              <StatTile key="ag" label="Agent runs" value={fmtNumber(c.agent_runs)} sub={c.agent_success_rate !== null ? `${c.agent_success_rate}% completed` : "No finished runs"} icon={<Clock className="h-4 w-4" />} to="/runs" />,
            ]}
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader title="Workflow executions" description={`Finished executions per day by outcome · ${fmtNumber(execTotal)} in period`} />
          <CardBody>{s ? <StatusBars data={s.charts.executions} /> : <Skeleton className="h-60" />}</CardBody>
        </Card>
        <Card>
          <CardHeader title="Processing activity" description="Agent runs, emails received and documents processed per day" />
          <CardBody>
            {s ? (
              <TrendChart
                data={s.charts.activity}
                series={[
                  { key: "agent_runs", label: "Agent runs" },
                  { key: "emails", label: "Emails" },
                  { key: "documents", label: "Documents" },
                ]}
              />
            ) : (
              <Skeleton className="h-60" />
            )}
          </CardBody>
        </Card>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card>
          <CardHeader title="Emails by category" description="As classified by the Email Agent" actions={<Link to="/inbox" className="text-xs text-accent hover:underline">Inbox</Link>} />
          <CardBody>{s ? <BreakdownBars data={Object.entries(s.charts.emails_by_category).map(([label, value]) => ({ label: titleCase(label), value }))} /> : <Skeleton className="h-40" />}</CardBody>
        </Card>
        <Card>
          <CardHeader title="Documents by type" description={s?.invoice_value.value != null ? `Invoice value processed: ${fmtMoney(s.invoice_value.value, s.invoice_value.unit)}` : "Classified by the Document Agent"} actions={<Link to="/documents" className="text-xs text-accent hover:underline">Documents</Link>} />
          <CardBody>{s ? <BreakdownBars data={Object.entries(s.charts.documents_by_type).map(([label, value]) => ({ label: titleCase(label), value }))} /> : <Skeleton className="h-40" />}</CardBody>
        </Card>
        <Card>
          <CardHeader title="Business KPIs" description="Custom indicators" actions={<Link to="/analytics?tab=kpis" className="text-xs text-accent hover:underline">Manage</Link>} />
          <CardBody>
            {s && !s.kpis.length && <EmptyState title="No KPIs defined" description="Define KPIs from platform metrics or your own business datasets." />}
            <div className="space-y-3">
              {s?.kpis.slice(0, 4).map((k) => (
                <div key={k.id} className="rounded-lg border border-border p-3">
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="truncate text-[13px] text-muted">{k.name}</span>
                    <span className="text-sm font-semibold tabular">
                      {fmtNumber(k.value, 2)} <span className="text-xs font-normal text-muted">{k.unit}</span>
                    </span>
                  </div>
                  <Sparkline data={k.series} />
                  {k.target !== null && <div className={cn("text-[11px]", k.on_target ? "text-good" : "text-warn")}>{k.on_target ? "On target" : "Below target"} · target {fmtNumber(k.target, 2)}</div>}
                </div>
              ))}
            </div>
          </CardBody>
        </Card>
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <Card className="xl:col-span-3">
          <CardHeader title="AI agent performance" description="Runs in the selected period" />
          {s && !s.agents.length ? (
            <EmptyState icon={<Bot className="h-5 w-5" />} title="No agent runs yet" description="Runs appear here when emails arrive, documents are uploaded or agents are run manually." />
          ) : (
            <Table>
              <thead>
                <tr>
                  <Th>Agent</Th>
                  <Th className="text-right">Runs</Th>
                  <Th className="text-right">Success</Th>
                  <Th className="text-right">Failed</Th>
                  <Th className="text-right">Avg duration</Th>
                  <Th className="text-right">Tokens</Th>
                </tr>
              </thead>
              <tbody>
                {s?.agents.map((a) => (
                  <Tr key={a.agent_id} onClick={() => navigate(`/agents/${a.agent_id}`)}>
                    <Td className="font-medium">{a.name}</Td>
                    <Td className="text-right tabular">{a.runs}</Td>
                    <Td className="text-right tabular">{a.success_rate !== null ? `${a.success_rate}%` : "—"}</Td>
                    <Td className={cn("text-right tabular", a.failed > 0 && "text-bad")}>{a.failed}</Td>
                    <Td className="text-right tabular">{fmtDuration(a.avg_duration_seconds)}</Td>
                    <Td className="text-right tabular">{fmtNumber(a.tokens)}</Td>
                  </Tr>
                ))}
              </tbody>
            </Table>
          )}
        </Card>
        <Card className="xl:col-span-2">
          <CardHeader title="Recent activity" />
          <div className="max-h-[420px] overflow-y-auto px-5 pb-4">
            {activity.data && !activity.data.length && <EmptyState icon={<Inbox className="h-5 w-5" />} title="No activity yet" />}
            <ol className="relative space-y-3 border-l border-border pl-4">
              {activity.data?.map((a) => {
                const link = activityLink(a);
                const content = (
                  <>
                    <span className={cn("absolute -left-[21px] mt-1.5 h-2.5 w-2.5 rounded-full ring-4 ring-surface", activityDot(a.type))} />
                    <div className="flex items-baseline justify-between gap-2">
                      <span className="text-[13px] font-medium text-fg">{a.label}</span>
                      <span className="shrink-0 text-[11px] text-subtle">{fmtRelative(a.at)}</span>
                    </div>
                    {a.detail && <p className="line-clamp-2 text-xs text-muted">{a.detail}</p>}
                  </>
                );
                return (
                  <li key={a.id} className="relative">
                    {link ? (
                      <Link to={link} className="block rounded-md hover:bg-surface-2/60">
                        {content}
                      </Link>
                    ) : (
                      content
                    )}
                  </li>
                );
              })}
            </ol>
          </div>
        </Card>
      </div>
      <p className="mt-6 flex items-center gap-1.5 text-xs text-subtle">
        <FileText className="h-3.5 w-3.5" /> All figures are computed from Nexus operational data. Time saved is an estimate based on configured baselines.
      </p>
    </>
  );
}
