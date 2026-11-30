import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Callout, ErrorState, LoadingBlock, PageHeader } from "@/components/ui/misc";
import { Delta } from "@/components/ui/stat";
import { Table, Td, Th, Tr } from "@/components/ui/table";
import { api, download } from "@/lib/api";
import { fmtDate, fmtNumber } from "@/lib/utils";

type Report = {
  id: string;
  title: string;
  status: string;
  period_start: string;
  period_end: string;
  narrative: string | null;
  highlights: string[];
  recommendations: string[];
  anomalies: { label: string; date: string; value: number; expected: number; z_score: number | string; bad: boolean }[];
  metrics: { data_limitations?: string[] };
  metric_rows: { metric: string; key: string; value: number | null; unit: string; previous: number | null; change_pct: number | null; note: string }[];
  agent_run_id: string | null;
  source: string;
  created_at: string;
};

const LOWER_IS_BETTER = new Set(["emails_urgent", "documents_with_issues", "workflow_executions_failed", "agent_runs_failed", "approvals_rejected", "avg_workflow_duration_seconds", "avg_agent_run_seconds", "avg_approval_hours", "tokens_used"]);

export function ReportDetailPage() {
  const { id } = useParams();
  const report = useQuery({ queryKey: ["report", id], queryFn: () => api<Report>(`/reports/${id}`), refetchInterval: (q) => (q.state.data?.status === "pending" ? 3000 : false) });
  if (report.isError) return <Card><ErrorState error={report.error} /></Card>;
  if (!report.data) return <Card><LoadingBlock /></Card>;
  const r = report.data;
  const exportAs = (format: string) => download(`/reports/${id}/export`, { format }, `report.${format}`);
  return (
    <>
      <PageHeader
        breadcrumb={<Link to="/analytics?tab=reports" className="hover:text-fg">Reports</Link>}
        title={
          <span className="flex items-center gap-3">
            {r.title} <StatusBadge status={r.status} />
          </span>
        }
        description={`${fmtDate(r.period_start, false)} – ${fmtDate(r.period_end, false)} · ${r.source} · generated ${fmtDate(r.created_at)}`}
        actions={
          <>
            {["md", "csv", "html", "json"].map((f) => (
              <Button key={f} size="sm" onClick={() => exportAs(f)} disabled={r.status === "pending"}>
                <Download className="h-3.5 w-3.5" /> {f.toUpperCase()}
              </Button>
            ))}
          </>
        }
      />
      {r.status === "pending" && (
        <div className="mb-4">
          <Callout title="The Reporting Agent is analysing the data…" action={r.agent_run_id && <Link to={`/runs/${r.agent_run_id}`}><Button size="sm">Watch run</Button></Link>}>
            Metrics below are already final; the narrative appears when the agent finishes.
          </Callout>
        </div>
      )}
      <div className="grid gap-4 xl:grid-cols-3">
        <div className="space-y-4 xl:col-span-2">
          <Card>
            <CardHeader title="Executive summary" description="Written by the Reporting Agent from the metrics on this page" />
            <CardBody>
              <p className="text-sm leading-relaxed">{r.narrative ?? "—"}</p>
            </CardBody>
          </Card>
          <Card>
            <CardHeader title="Metrics" description="Current period vs the previous period of equal length" />
            <Table>
              <thead>
                <tr>
                  <Th>Metric</Th>
                  <Th className="text-right">Value</Th>
                  <Th className="text-right">Previous</Th>
                  <Th className="text-right">Change</Th>
                </tr>
              </thead>
              <tbody>
                {r.metric_rows.map((m) => (
                  <Tr key={m.key}>
                    <Td>
                      {m.metric} {m.note && <span className="text-xs text-muted">({m.note})</span>}
                    </Td>
                    <Td className="text-right tabular">
                      {fmtNumber(m.value, 2)} <span className="text-xs text-muted">{m.unit}</span>
                    </Td>
                    <Td className="text-right tabular text-muted">{fmtNumber(m.previous, 2)}</Td>
                    <Td className="text-right">{m.change_pct !== null ? <Delta value={m.change_pct} goodWhenUp={!LOWER_IS_BETTER.has(m.key)} /> : <span className="text-subtle">—</span>}</Td>
                  </Tr>
                ))}
              </tbody>
            </Table>
          </Card>
        </div>
        <div className="space-y-4">
          <Card>
            <CardHeader title="Highlights" />
            <CardBody>
              {r.highlights.length ? <ul className="list-disc space-y-1.5 pl-5 text-[13px]">{r.highlights.map((h, i) => <li key={i}>{h}</li>)}</ul> : <p className="text-[13px] text-muted">—</p>}
            </CardBody>
          </Card>
          <Card>
            <CardHeader title="Recommendations" description="Opinions of the Reporting Agent — validate before acting" />
            <CardBody>
              {r.recommendations.length ? <ul className="list-disc space-y-1.5 pl-5 text-[13px]">{r.recommendations.map((h, i) => <li key={i}>{h}</li>)}</ul> : <p className="text-[13px] text-muted">—</p>}
            </CardBody>
          </Card>
          {!!r.anomalies.length && (
            <Card>
              <CardHeader title="Anomalies" />
              <CardBody className="space-y-1.5 text-[13px]">
                {r.anomalies.map((a, i) => (
                  <p key={i}>
                    <span className="font-medium">{a.label}</span> on {a.date}: {a.value} (typical ≈ {a.expected})
                  </p>
                ))}
              </CardBody>
            </Card>
          )}
          {!!r.metrics.data_limitations?.length && (
            <Card>
              <CardHeader title="Data limitations" />
              <CardBody>
                <ul className="list-disc space-y-1 pl-5 text-[13px] text-muted">{r.metrics.data_limitations.map((h, i) => <li key={i}>{h}</li>)}</ul>
              </CardBody>
            </Card>
          )}
        </div>
      </div>
    </>
  );
}
