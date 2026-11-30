import { useQuery } from "@tanstack/react-query";
import { ExternalLink, RotateCcw } from "lucide-react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { RequireRole } from "@/components/layout/AppShell";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Callout, Code, ErrorState, KeyValue, LoadingBlock, PageHeader } from "@/components/ui/misc";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import type { Execution } from "@/lib/types";
import { fmtDate, fmtDuration, titleCase } from "@/lib/utils";

export function ExecutionDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const ex = useQuery({
    queryKey: ["execution", id],
    queryFn: () => api<Execution>(`/executions/${id}`),
    refetchInterval: (q) => (["running", "waiting", "pending"].includes(q.state.data?.status ?? "") ? 4000 : false),
  });
  const rerun = useAction(() => api<Execution>(`/executions/${id}/rerun`, { method: "POST" }), { success: "Re-triggered", onSuccess: (e) => navigate(`/workflows/executions/${e.id}`) });
  if (ex.isError) return <Card><ErrorState error={ex.error} /></Card>;
  if (!ex.data) return <Card><LoadingBlock /></Card>;
  const e = ex.data;
  const { _nexus, ...input } = e.input as Record<string, unknown>;
  return (
    <>
      <PageHeader
        breadcrumb={<Link to="/workflows?tab=executions" className="hover:text-fg">Executions</Link>}
        title={
          <span className="flex items-center gap-3">
            {e.workflow_name ?? "Execution"} <StatusBadge status={e.status} />
          </span>
        }
        description={`n8n execution ${e.n8n_execution_id ?? "(not assigned)"}`}
        actions={
          <>
            {e.n8n_url && (
              <a href={e.n8n_url} target="_blank" rel="noreferrer">
                <Button>
                  Open in n8n <ExternalLink className="h-3.5 w-3.5" />
                </Button>
              </a>
            )}
            {e.workflow_id && ["error", "crashed", "canceled", "success"].includes(e.status) && (
              <RequireRole role="operator">
                <Button variant="primary" loading={rerun.isPending} onClick={() => rerun.mutate()}>
                  <RotateCcw className="h-4 w-4" /> Re-run with same input
                </Button>
              </RequireRole>
            )}
          </>
        }
      />
      {e.error && (
        <div className="mb-4">
          <Callout tone="bad" title={`Failed${e.error_node ? ` at node "${e.error_node}"` : ""}`}>{e.error}</Callout>
        </div>
      )}
      <div className="grid gap-4 lg:grid-cols-3">
        <Card>
          <CardHeader title="Details" />
          <CardBody>
            <KeyValue
              items={[
                ["Source", titleCase(e.source)],
                ["Mode", e.mode ?? "—"],
                ["Started", fmtDate(e.started_at)],
                ["Finished", fmtDate(e.finished_at)],
                ["Duration", fmtDuration(e.duration_seconds)],
                ["Agent run", e.agent_run_id ? <Link to={`/runs/${e.agent_run_id}`} className="text-accent hover:underline">Open run</Link> : "—"],
                ["Retry of", e.retry_of_id ? <Link to={`/workflows/executions/${e.retry_of_id}`} className="text-accent hover:underline">{e.retry_of_id.slice(0, 8)}</Link> : "—"],
              ]}
            />
          </CardBody>
        </Card>
        <Card className="lg:col-span-2">
          <CardHeader title="Input payload" description="Sent by Nexus to the workflow webhook" />
          <CardBody>
            <Code>{JSON.stringify(input, null, 2)}</Code>
          </CardBody>
          {e.result && (
            <>
              <CardHeader title="Result" className="pt-0" />
              <CardBody>
                <Code>{JSON.stringify(e.result, null, 2)}</Code>
              </CardBody>
            </>
          )}
        </Card>
      </div>
    </>
  );
}
