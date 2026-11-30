import { useQuery } from "@tanstack/react-query";
import { Play, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { RequireRole } from "@/components/layout/AppShell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Field, Switch, Textarea } from "@/components/ui/form";
import { Callout, ErrorState, LoadingBlock, PageHeader, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/misc";
import { StatTile } from "@/components/ui/stat";
import { Pagination } from "@/components/ui/table";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useAction } from "@/lib/hooks";
import type { Agent, Page, Run } from "@/lib/types";
import { fmtNumber, fmtRelative, titleCase } from "@/lib/utils";
import { AgentForm, fromAgent, type AgentFormValue } from "./agentForm";
import { RunsTable } from "./runsTable";

export function AgentDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { can } = useAuth();
  const agent = useQuery({ queryKey: ["agents", id], queryFn: () => api<Agent>(`/agents/${id}`) });
  const [offset, setOffset] = useState(0);
  const runs = useQuery({ queryKey: ["runs", { agent: id, offset }], queryFn: () => api<Page<Run>>("/runs", { query: { agent_id: id, limit: 20, offset } }) });
  const [form, setForm] = useState<AgentFormValue | null>(null);
  const [runOpen, setRunOpen] = useState(false);
  const [task, setTask] = useState("");
  useEffect(() => {
    if (agent.data) setForm(fromAgent(agent.data));
  }, [agent.data]);

  const save = useAction(
    () => {
      const { slug: _s, template: _t, ...rest } = form!;
      return api(`/agents/${id}`, { method: "PATCH", body: { ...rest, model: rest.model || null } });
    },
    { success: "Agent saved", invalidate: [["agents"]] },
  );
  const toggle = useAction((enabled: boolean) => api(`/agents/${id}`, { method: "PATCH", body: { enabled } }), { invalidate: [["agents"]] });
  const run = useAction(() => api<Run>(`/agents/${id}/run`, { method: "POST", body: { task } }), { success: "Run started", onSuccess: (r) => navigate(`/runs/${r.id}`) });
  const remove = useAction(() => api(`/agents/${id}`, { method: "DELETE" }), { success: "Agent deleted", invalidate: [["agents"]], onSuccess: () => navigate("/agents") });

  if (agent.isError) return <Card><ErrorState error={agent.error} onRetry={() => agent.refetch()} /></Card>;
  if (!agent.data || !form) return <Card><LoadingBlock /></Card>;
  const a = agent.data;
  const runnable = !["email", "document"].includes(a.template);

  return (
    <>
      <PageHeader
        breadcrumb={<Link to="/agents" className="hover:text-fg">AI Agents</Link>}
        title={
          <span className="flex items-center gap-3">
            {a.name}
            <Badge>{titleCase(a.template)}</Badge>
          </span>
        }
        description={a.description}
        actions={
          <>
            <label className="mr-2 flex items-center gap-2 text-[13px] text-muted">
              <Switch checked={a.enabled} disabled={!can("manager")} onCheckedChange={(v) => toggle.mutate(v)} label="Enabled" />
              {a.enabled ? "Enabled" : "Disabled"}
            </label>
            {runnable && (
              <RequireRole role="operator">
                <Button variant="primary" disabled={!a.enabled} onClick={() => setRunOpen(true)}>
                  <Play className="h-4 w-4" /> Run agent
                </Button>
              </RequireRole>
            )}
          </>
        }
      />
      <div className="mb-5 grid grid-cols-2 gap-3 md:grid-cols-4">
        <StatTile label="Total runs" value={fmtNumber(a.stats.runs_total)} sub={a.stats.last_run_at ? `Last ${fmtRelative(a.stats.last_run_at)}` : "Never run"} />
        <StatTile label="Completed" value={fmtNumber(a.stats.runs_completed)} />
        <StatTile label="Failed" value={fmtNumber(a.stats.runs_failed)} />
        <StatTile label="Tokens used" value={fmtNumber(a.stats.tokens_total)} sub={`${a.stats.runs_awaiting_approval} awaiting approval`} />
      </div>
      {!runnable && (
        <div className="mb-4">
          <Callout title={a.template === "email" ? "Runs automatically on inbound email" : "Runs automatically on document upload"}>
            {a.template === "email" ? "Emails arrive through the n8n intake workflow; each one starts a run of this agent." : "Every uploaded document is processed by this agent in a background worker."}
          </Callout>
        </div>
      )}
      <Tabs defaultValue="runs">
        <TabsList>
          <TabsTrigger value="runs">Execution history</TabsTrigger>
          <TabsTrigger value="config">Configuration</TabsTrigger>
        </TabsList>
        <TabsContent value="runs">
          <Card>
            {runs.isLoading ? <LoadingBlock /> : runs.isError ? <ErrorState error={runs.error} /> : <RunsTable runs={runs.data!.items} showAgent={false} />}
            {runs.data && <Pagination total={runs.data.total} limit={20} offset={offset} onChange={setOffset} />}
          </Card>
        </TabsContent>
        <TabsContent value="config">
          <Card>
            <CardHeader
              title="Configuration"
              description="Changes apply to new runs."
              actions={
                can("manager") && (
                  <>
                    {!a.is_system && (
                      <Button variant="danger-ghost" size="sm" onClick={() => confirm(`Delete ${a.name}?`) && remove.mutate()}>
                        <Trash2 className="h-3.5 w-3.5" /> Delete
                      </Button>
                    )}
                    <Button variant="primary" size="sm" loading={save.isPending} onClick={() => save.mutate()}>
                      Save changes
                    </Button>
                  </>
                )
              }
            />
            <CardBody>
              <fieldset disabled={!can("manager")}>
                <AgentForm value={form} onChange={setForm} isNew={false} />
              </fieldset>
            </CardBody>
          </Card>
        </TabsContent>
      </Tabs>

      <Dialog
        open={runOpen}
        onOpenChange={setRunOpen}
        title={`Run ${a.name}`}
        description="The agent works on this task with its configured tools. Actions that match approval rules will pause for a decision."
        footer={
          <>
            <Button onClick={() => setRunOpen(false)}>Cancel</Button>
            <Button variant="primary" disabled={task.trim().length < 3} loading={run.isPending} onClick={() => run.mutate()}>
              Start run
            </Button>
          </>
        }
      >
        <Field label="Task">
          <Textarea value={task} onChange={(e) => setTask(e.target.value)} rows={5} autoFocus />
        </Field>
      </Dialog>
    </>
  );
}
