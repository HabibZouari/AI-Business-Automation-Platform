import { useQuery } from "@tanstack/react-query";
import { Bot, GitMerge, Plus } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { RequireRole } from "@/components/layout/AppShell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Field, Switch, Textarea } from "@/components/ui/form";
import { EmptyState, ErrorState, PageHeader, Skeleton } from "@/components/ui/misc";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useAction } from "@/lib/hooks";
import type { Agent, Run } from "@/lib/types";
import { fmtNumber, fmtRelative, titleCase } from "@/lib/utils";
import { AgentForm, emptyAgent } from "./agentForm";

export function AgentsPage() {
  const { can } = useAuth();
  const navigate = useNavigate();
  const agents = useQuery({ queryKey: ["agents"], queryFn: () => api<Agent[]>("/agents") });
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState(emptyAgent());
  const [orchestrating, setOrchestrating] = useState(false);
  const [task, setTask] = useState("");

  const create = useAction(
    () => api<Agent>("/agents", { method: "POST", body: { ...form, model: form.model || null } }),
    { success: "Agent created", invalidate: [["agents"]], onSuccess: (a) => navigate(`/agents/${a.id}`) },
  );
  const toggle = useAction((a: Agent) => api(`/agents/${a.id}`, { method: "PATCH", body: { enabled: !a.enabled } }), { invalidate: [["agents"]] });
  const orchestrate = useAction(() => api<Run>("/agents/orchestrate", { method: "POST", body: { task } }), { success: "Orchestration started", onSuccess: (r) => navigate(`/runs/${r.id}`) });

  return (
    <>
      <PageHeader
        title="AI Agents"
        description="Configure agents, their tools, knowledge and permissions. Agents act only through controlled tools; sensitive actions go through human approval."
        actions={
          <>
            <RequireRole role="operator">
              <Button onClick={() => setOrchestrating(true)}>
                <GitMerge className="h-4 w-4" /> Orchestrate task
              </Button>
            </RequireRole>
            <RequireRole role="manager">
              <Button variant="primary" onClick={() => (setForm(emptyAgent()), setCreating(true))}>
                <Plus className="h-4 w-4" /> New agent
              </Button>
            </RequireRole>
          </>
        }
      />
      {agents.isError && <Card><ErrorState error={agents.error} onRetry={() => agents.refetch()} /></Card>}
      {agents.isLoading && (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-48 rounded-xl" />)}
        </div>
      )}
      {agents.data && !agents.data.length && <Card><EmptyState icon={<Bot className="h-5 w-5" />} title="No agents" /></Card>}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {agents.data?.map((a) => (
          <Card key={a.id} className="flex flex-col p-5 transition-colors hover:border-border-strong">
            <div className="flex items-start justify-between gap-3">
              <Link to={`/agents/${a.id}`} className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-accent">
                    <Bot className="h-4 w-4" />
                  </span>
                  <div className="min-w-0">
                    <h3 className="truncate text-sm font-semibold text-fg hover:underline">{a.name}</h3>
                    <div className="flex gap-1.5">
                      <Badge>{titleCase(a.template)}</Badge>
                      {a.is_system && <Badge tone="accent">Built-in</Badge>}
                    </div>
                  </div>
                </div>
              </Link>
              <Switch checked={a.enabled} disabled={!can("manager")} onCheckedChange={() => toggle.mutate(a)} label={`Enable ${a.name}`} />
            </div>
            <p className="mt-3 line-clamp-2 flex-1 text-[13px] text-muted">{a.description || a.role}</p>
            <div className="mt-4 grid grid-cols-3 gap-2 border-t border-border pt-3 text-center">
              <div>
                <div className="text-sm font-semibold tabular">{fmtNumber(a.stats.runs_total)}</div>
                <div className="text-[11px] text-muted">Runs</div>
              </div>
              <div>
                <div className="text-sm font-semibold tabular">{a.stats.runs_completed + a.stats.runs_failed ? `${Math.round((100 * a.stats.runs_completed) / (a.stats.runs_completed + a.stats.runs_failed))}%` : "—"}</div>
                <div className="text-[11px] text-muted">Success</div>
              </div>
              <div>
                <div className="text-sm font-semibold tabular">{a.tools.length}</div>
                <div className="text-[11px] text-muted">Tools</div>
              </div>
            </div>
            <div className="mt-3 flex items-center justify-between text-[11px] text-subtle">
              <span>{a.stats.last_run_at ? `Last run ${fmtRelative(a.stats.last_run_at)}` : "Never run"}</span>
              {a.stats.runs_awaiting_approval > 0 && <Badge tone="warn">{a.stats.runs_awaiting_approval} awaiting approval</Badge>}
            </div>
          </Card>
        ))}
      </div>

      <Dialog
        open={creating}
        onOpenChange={setCreating}
        title="New agent"
        description="Agents are built from a template that defines their execution graph."
        size="xl"
        footer={
          <>
            <Button onClick={() => setCreating(false)}>Cancel</Button>
            <Button variant="primary" loading={create.isPending} disabled={!form.name || !form.slug} onClick={() => create.mutate()}>
              Create agent
            </Button>
          </>
        }
      >
        <AgentForm value={form} onChange={setForm} isNew />
      </Dialog>

      <Dialog
        open={orchestrating}
        onOpenChange={setOrchestrating}
        title="Orchestrate a task"
        description="The orchestrator plans which agents are needed, delegates sub-tasks to them and combines their results."
        footer={
          <>
            <Button onClick={() => setOrchestrating(false)}>Cancel</Button>
            <Button variant="primary" disabled={task.trim().length < 3} loading={orchestrate.isPending} onClick={() => orchestrate.mutate()}>
              Start
            </Button>
          </>
        }
      >
        <Field label="Task">
          <Textarea value={task} onChange={(e) => setTask(e.target.value)} rows={5} placeholder="e.g. Review this week's operational metrics and create follow-up tasks for anything that needs attention." />
        </Field>
      </Dialog>
    </>
  );
}
