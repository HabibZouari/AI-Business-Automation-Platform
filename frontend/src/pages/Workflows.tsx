import { useQuery } from "@tanstack/react-query";
import { Download, ExternalLink, Package, Play, Plus, RefreshCw, Trash2, Upload, Zap } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { RequireRole } from "@/components/layout/AppShell";
import { Badge, RiskBadge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Select, Switch, Textarea } from "@/components/ui/form";
import { Callout, EmptyState, ErrorState, LoadingBlock, PageHeader, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/misc";
import { FilterBar, Pagination, Table, Td, Th, Tr } from "@/components/ui/table";
import { api, download } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useAction } from "@/lib/hooks";
import type { Agent, Execution, Page, Workflow } from "@/lib/types";
import { fmtDate, fmtDuration, fmtRelative, titleCase } from "@/lib/utils";

type Connection = { base_url: string; editor_url: string; reachable: boolean; has_api_key: boolean; status: string; last_checked_at: string | null; last_error: string | null; pack_installed: boolean };

export function WorkflowsPage() {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") ?? "workflows";
  return (
    <>
      <PageHeader title="Workflow Automation" description="n8n executes the workflows. Nexus connects to it, triggers workflows through authenticated webhooks, receives execution events and monitors every run." />
      <ConnectionBanner />
      <Tabs value={tab} onValueChange={(v) => setParams({ tab: v })}>
        <TabsList>
          <TabsTrigger value="workflows">Workflows</TabsTrigger>
          <TabsTrigger value="executions">Executions</TabsTrigger>
          <TabsTrigger value="events">Event triggers</TabsTrigger>
          <TabsTrigger value="schedules">Schedules</TabsTrigger>
        </TabsList>
        <TabsContent value="workflows">
          <WorkflowList />
        </TabsContent>
        <TabsContent value="executions">
          <Executions initialStatus={params.get("status") ?? ""} />
        </TabsContent>
        <TabsContent value="events">
          <Subscriptions />
        </TabsContent>
        <TabsContent value="schedules">
          <Schedules />
        </TabsContent>
      </Tabs>
    </>
  );
}

function ConnectionBanner() {
  const conn = useQuery({ queryKey: ["connection"], queryFn: () => api<Connection>("/workflows/connection"), refetchInterval: 60000 });
  const install = useAction(() => api<{ workflows: { key: string; action: string }[] }>("/workflows/install-pack", { method: "POST" }), {
    success: (r) => `Workflow pack installed (${r.workflows.length} workflows)`,
    invalidate: [["workflows"], ["connection"]],
  });
  const c = conn.data;
  if (!c) return null;
  if (!c.reachable || !c.has_api_key) {
    return (
      <div className="mb-5">
        <Callout tone="warn" title={!c.reachable ? `n8n is not reachable at ${c.base_url}` : "n8n API key missing"} action={<Link to="/integrations"><Button size="sm">Configure n8n</Button></Link>}>
          {!c.reachable ? "Start the n8n container or correct the base URL in Integrations." : "Create an API key in n8n (Settings → n8n API) and add it in Integrations → n8n."}
        </Callout>
      </div>
    );
  }
  return (
    <div className="mb-5 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-surface px-4 py-3">
      <div className="flex items-center gap-3 text-[13px]">
        <StatusBadge status={c.status === "error" ? "error" : "connected"} label={c.status === "error" ? "Sync error" : "Connected"} />
        <span className="text-muted">
          n8n at <span className="font-mono text-fg">{c.base_url}</span>
          {c.last_checked_at && ` · synced ${fmtRelative(c.last_checked_at)}`}
        </span>
        {c.last_error && c.status === "error" && <span className="text-bad">{c.last_error}</span>}
      </div>
      <div className="flex items-center gap-2">
        <a href={c.editor_url} target="_blank" rel="noreferrer">
          <Button size="sm" variant="ghost">
            Open n8n editor <ExternalLink className="h-3.5 w-3.5" />
          </Button>
        </a>
        <RequireRole role="admin">
          <Button size="sm" onClick={() => install.mutate()} loading={install.isPending}>
            <Package className="h-3.5 w-3.5" /> {c.pack_installed ? "Update workflow pack" : "Install workflow pack"}
          </Button>
        </RequireRole>
      </div>
    </div>
  );
}

function WorkflowList() {
  const { can } = useAuth();
  const navigate = useNavigate();
  const workflows = useQuery({ queryKey: ["workflows"], queryFn: () => api<Workflow[]>("/workflows") });
  const sync = useAction(() => api<{ workflows: number }>("/workflows/sync", { method: "POST" }), { success: (r) => `Synced ${r.workflows} workflows`, invalidate: [["workflows"], ["executions"], ["connection"]] });
  const toggle = useAction((w: Workflow) => api(`/workflows/${w.id}/${w.active ? "deactivate" : "activate"}`, { method: "POST" }), { success: "Workflow updated in n8n", invalidate: [["workflows"]] });
  const setRisk = useAction(({ id, risk_level }: { id: string; risk_level: string }) => api(`/workflows/${id}`, { method: "PATCH", body: { risk_level } }), { success: "Risk level updated", invalidate: [["workflows"]] });
  const [trigger, setTrigger] = useState<Workflow | null>(null);
  const [payload, setPayload] = useState("{}");
  const [reason, setReason] = useState("");
  const [importOpen, setImportOpen] = useState(false);
  const [importText, setImportText] = useState("");
  const [importActivate, setImportActivate] = useState(false);

  const run = useAction(
    () => api<{ approval_required: boolean; approval_id?: string; execution?: Execution }>(`/workflows/${trigger!.id}/trigger`, { method: "POST", body: { payload: JSON.parse(payload || "{}"), reason } }),
    {
      invalidate: [["executions"], ["workflows"]],
      success: (r) => (r.approval_required ? "High-impact workflow: an approval request was created" : `Triggered — n8n execution ${r.execution?.n8n_execution_id ?? ""}`),
      onSuccess: (r) => {
        setTrigger(null);
        if (r.approval_required && r.approval_id) navigate(`/approvals/${r.approval_id}`);
        else if (r.execution) navigate(`/workflows/executions/${r.execution.id}`);
      },
    },
  );
  const doImport = useAction(() => api<Workflow>("/workflows/import", { method: "POST", body: { definition: JSON.parse(importText), activate: importActivate } }), {
    success: "Workflow imported into n8n",
    invalidate: [["workflows"]],
    onSuccess: () => (setImportOpen(false), setImportText("")),
  });
  let payloadValid = true;
  try {
    JSON.parse(payload || "{}");
  } catch {
    payloadValid = false;
  }

  return (
    <Card>
      <CardHeader
        title="Workflows"
        description="Synced from n8n every minute. Build and edit workflows in the n8n editor."
        actions={
          <>
            <RequireRole role="admin">
              <Button size="sm" onClick={() => setImportOpen(true)}>
                <Upload className="h-3.5 w-3.5" /> Import
              </Button>
            </RequireRole>
            <RequireRole role="operator">
              <Button size="sm" onClick={() => sync.mutate()} loading={sync.isPending}>
                <RefreshCw className="h-3.5 w-3.5" /> Sync now
              </Button>
            </RequireRole>
          </>
        }
      />
      {workflows.isLoading ? (
        <LoadingBlock />
      ) : workflows.isError ? (
        <ErrorState error={workflows.error} />
      ) : !workflows.data?.length ? (
        <EmptyState icon={<Zap className="h-5 w-5" />} title="No workflows synced" description="Install the Nexus workflow pack or create workflows in n8n, then sync." />
      ) : (
        <Table>
          <thead>
            <tr>
              <Th>Workflow</Th>
              <Th>Triggers</Th>
              <Th>Risk</Th>
              <Th className="text-right">Executions</Th>
              <Th className="text-right">Last run</Th>
              <Th>Active</Th>
              <Th />
            </tr>
          </thead>
          <tbody>
            {workflows.data.map((w) => (
              <Tr key={w.id}>
                <Td className="max-w-md">
                  <div className="font-medium">{w.name}</div>
                  <div className="line-clamp-1 text-xs text-muted">{w.description || (w.key ? w.key : `n8n id ${w.n8n_workflow_id}`)}</div>
                </Td>
                <Td>
                  <div className="flex flex-wrap gap-1">
                    {w.trigger_types.map((t) => (
                      <Badge key={t}>{t}</Badge>
                    ))}
                  </div>
                </Td>
                <Td>
                  {can("manager") ? (
                    <Select value={w.risk_level} onChange={(e) => setRisk.mutate({ id: w.id, risk_level: e.target.value })} className="h-7 w-24 text-xs" aria-label="Risk level">
                      <option value="low">Low</option>
                      <option value="medium">Medium</option>
                      <option value="high">High</option>
                    </Select>
                  ) : (
                    <RiskBadge risk={w.risk_level} />
                  )}
                </Td>
                <Td className="text-right tabular whitespace-nowrap">
                  {w.stats.executions ?? 0}
                  {!!w.stats.failed && <span className="text-bad"> · {w.stats.failed} failed</span>}
                </Td>
                <Td className="text-right text-muted">{fmtRelative(w.stats.last_execution_at)}</Td>
                <Td>
                  <Switch checked={w.active} disabled={!can("manager") || w.trigger_types.includes("error")} onCheckedChange={() => toggle.mutate(w)} label={`Activate ${w.name}`} />
                </Td>
                <Td className="whitespace-nowrap text-right">
                  {w.webhook_path && (
                    <RequireRole role="operator">
                      <Button size="sm" variant="ghost" disabled={!w.active} onClick={() => (setTrigger(w), setPayload("{}"), setReason(""))}>
                        <Play className="h-3.5 w-3.5" /> Run
                      </Button>
                    </RequireRole>
                  )}
                  <RequireRole role="operator">
                    <Button size="icon" variant="ghost" aria-label="Export" onClick={() => download(`/workflows/${w.id}/export`).catch(() => undefined)}>
                      <Download className="h-3.5 w-3.5" />
                    </Button>
                  </RequireRole>
                </Td>
              </Tr>
            ))}
          </tbody>
        </Table>
      )}
      <Dialog
        open={!!trigger}
        onOpenChange={(o) => !o && setTrigger(null)}
        title={`Run "${trigger?.name}"`}
        description={trigger?.risk_level === "high" ? "This workflow is high-impact: running it creates an approval request first." : "Sends the payload to the workflow's webhook trigger in n8n."}
        footer={
          <>
            <Button onClick={() => setTrigger(null)}>Cancel</Button>
            <Button variant="primary" disabled={!payloadValid} loading={run.isPending} onClick={() => run.mutate()}>
              {trigger?.risk_level === "high" ? "Request approval" : "Run workflow"}
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <Field label="JSON payload" error={payloadValid ? undefined : "Invalid JSON"}>
            <Textarea value={payload} onChange={(e) => setPayload(e.target.value)} rows={8} className="font-mono text-xs" />
          </Field>
          <Field label="Reason (recorded in the audit log)">
            <Input value={reason} onChange={(e) => setReason(e.target.value)} />
          </Field>
        </div>
      </Dialog>
      <Dialog
        open={importOpen}
        onOpenChange={setImportOpen}
        title="Import workflow into n8n"
        description="Paste an n8n workflow export (JSON with name, nodes and connections)."
        size="lg"
        footer={
          <>
            <Button onClick={() => setImportOpen(false)}>Cancel</Button>
            <Button variant="primary" disabled={!importText} loading={doImport.isPending} onClick={() => doImport.mutate()}>
              Import
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          <input
            type="file"
            accept=".json,application/json"
            className="text-[13px]"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) f.text().then(setImportText);
            }}
          />
          <Textarea value={importText} onChange={(e) => setImportText(e.target.value)} rows={12} className="font-mono text-xs" placeholder='{"name": "...", "nodes": [...], "connections": {...}}' />
          <label className="flex items-center gap-2 text-[13px]">
            <Switch checked={importActivate} onCheckedChange={setImportActivate} label="Activate" /> Activate after import
          </label>
        </div>
      </Dialog>
    </Card>
  );
}

function Executions({ initialStatus }: { initialStatus: string }) {
  const navigate = useNavigate();
  const [status, setStatus] = useState(initialStatus);
  const [workflowId, setWorkflowId] = useState("");
  const [offset, setOffset] = useState(0);
  const workflows = useQuery({ queryKey: ["workflows"], queryFn: () => api<Workflow[]>("/workflows") });
  const executions = useQuery({
    queryKey: ["executions", { status, workflowId, offset }],
    queryFn: () => api<Page<Execution>>("/executions", { query: { status, workflow_id: workflowId, limit: 25, offset } }),
    refetchInterval: 15000,
  });
  const counts = executions.data?.counts ?? {};
  return (
    <Card>
      <FilterBar>
        <Select value={workflowId} onChange={(e) => (setWorkflowId(e.target.value), setOffset(0))} className="w-72" aria-label="Workflow">
          <option value="">All workflows</option>
          {workflows.data?.map((w) => (
            <option key={w.id} value={w.id}>
              {w.name}
            </option>
          ))}
        </Select>
        <Select value={status} onChange={(e) => (setStatus(e.target.value), setOffset(0))} className="w-44" aria-label="Status">
          <option value="">All statuses</option>
          <option value="running,waiting,pending">Running / waiting</option>
          <option value="success">Successful</option>
          <option value="error,crashed">Failed</option>
        </Select>
        <div className="ml-auto flex gap-3 text-xs text-muted">
          <span>{counts.success ?? 0} successful</span>
          <span className="text-bad">{(counts.error ?? 0) + (counts.crashed ?? 0)} failed</span>
          <span>{(counts.running ?? 0) + (counts.waiting ?? 0) + (counts.pending ?? 0)} running</span>
        </div>
      </FilterBar>
      {executions.isLoading ? (
        <LoadingBlock />
      ) : executions.isError ? (
        <ErrorState error={executions.error} />
      ) : !executions.data?.items.length ? (
        <EmptyState title="No executions" description="Executions triggered by Nexus, events, schedules or n8n itself appear here." />
      ) : (
        <Table>
          <thead>
            <tr>
              <Th>Status</Th>
              <Th>Workflow</Th>
              <Th>n8n ID</Th>
              <Th>Source</Th>
              <Th className="text-right">Duration</Th>
              <Th className="text-right">Started</Th>
              <Th>Error</Th>
            </tr>
          </thead>
          <tbody>
            {executions.data.items.map((e) => (
              <Tr key={e.id} onClick={() => navigate(`/workflows/executions/${e.id}`)}>
                <Td>
                  <StatusBadge status={e.status} />
                </Td>
                <Td className="font-medium">{e.workflow_name ?? `n8n ${e.n8n_workflow_id}`}</Td>
                <Td className="font-mono text-xs text-muted">{e.n8n_execution_id ?? "—"}</Td>
                <Td>{titleCase(e.source)}</Td>
                <Td className="text-right tabular">{fmtDuration(e.duration_seconds)}</Td>
                <Td className="text-right whitespace-nowrap text-muted">{fmtRelative(e.started_at)}</Td>
                <Td className="max-w-xs truncate text-bad">{e.error ?? ""}</Td>
              </Tr>
            ))}
          </tbody>
        </Table>
      )}
      {executions.data && <Pagination total={executions.data.total} limit={25} offset={offset} onChange={setOffset} />}
    </Card>
  );
}

type Subscription = { id: string; event_type: string; workflow_id: string; workflow_name: string | null; enabled: boolean };

function Subscriptions() {
  const subs = useQuery({ queryKey: ["subscriptions"], queryFn: () => api<Subscription[]>("/event-subscriptions") });
  const types = useQuery({ queryKey: ["event-types"], queryFn: () => api<{ type: string; description: string }[]>("/event-types") });
  const workflows = useQuery({ queryKey: ["workflows"], queryFn: () => api<Workflow[]>("/workflows") });
  const events = useQuery({ queryKey: ["events"], queryFn: () => api<{ id: string; type: string; created_at: string; dispatched_to: { target: string; ok: boolean }[] }[]>("/events", { query: { limit: 15 } }) });
  const [open, setOpen] = useState(false);
  const [eventType, setEventType] = useState("");
  const [workflowId, setWorkflowId] = useState("");
  const create = useAction(() => api("/event-subscriptions", { method: "POST", body: { event_type: eventType, workflow_id: workflowId } }), { success: "Event trigger created", invalidate: [["subscriptions"]], onSuccess: () => setOpen(false) });
  const toggle = useAction((s: Subscription) => api(`/event-subscriptions/${s.id}`, { method: "PATCH", body: { enabled: !s.enabled } }), { invalidate: [["subscriptions"]] });
  const remove = useAction((id: string) => api(`/event-subscriptions/${id}`, { method: "DELETE" }), { success: "Removed", invalidate: [["subscriptions"]] });
  const webhookWorkflows = workflows.data?.filter((w) => w.webhook_path) ?? [];
  return (
    <div className="grid gap-4 xl:grid-cols-3">
      <Card className="xl:col-span-2">
        <CardHeader
          title="Event-driven triggers"
          description="When a Nexus event occurs, the subscribed n8n workflows are triggered with the event payload."
          actions={
            <RequireRole role="manager">
              <Button size="sm" variant="primary" onClick={() => setOpen(true)}>
                <Plus className="h-3.5 w-3.5" /> Add trigger
              </Button>
            </RequireRole>
          }
        />
        {!subs.data?.length ? (
          <EmptyState title="No event triggers" />
        ) : (
          <Table>
            <thead>
              <tr>
                <Th>Event</Th>
                <Th>Workflow</Th>
                <Th>Enabled</Th>
                <Th />
              </tr>
            </thead>
            <tbody>
              {subs.data.map((s) => (
                <Tr key={s.id}>
                  <Td className="font-mono text-xs">{s.event_type}</Td>
                  <Td>{s.workflow_name}</Td>
                  <Td>
                    <Switch checked={s.enabled} onCheckedChange={() => toggle.mutate(s)} label="Enabled" />
                  </Td>
                  <Td className="text-right">
                    <RequireRole role="manager">
                      <Button size="icon" variant="ghost" aria-label="Delete" onClick={() => remove.mutate(s.id)}>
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
      <Card>
        <CardHeader title="Recent events" />
        <ul className="divide-y divide-border px-5 pb-3">
          {events.data?.map((e) => (
            <li key={e.id} className="py-2 text-[13px]">
              <div className="flex justify-between gap-2">
                <span className="font-mono text-xs">{e.type}</span>
                <span className="text-[11px] text-subtle">{fmtRelative(e.created_at)}</span>
              </div>
              {!!e.dispatched_to?.length && (
                <div className="mt-0.5 text-[11px] text-muted">
                  → {e.dispatched_to.filter((d) => d.ok).length}/{e.dispatched_to.length} deliveries ok
                </div>
              )}
            </li>
          ))}
        </ul>
      </Card>
      <Dialog
        open={open}
        onOpenChange={setOpen}
        title="New event trigger"
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" disabled={!eventType || !workflowId} loading={create.isPending} onClick={() => create.mutate()}>
              Create
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <Field label="When this event occurs">
            <Select value={eventType} onChange={(e) => setEventType(e.target.value)}>
              <option value="">Select an event…</option>
              {types.data?.map((t) => (
                <option key={t.type} value={t.type}>
                  {t.type} — {t.description}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Trigger this workflow" hint="Only workflows with a webhook trigger can be started by events.">
            <Select value={workflowId} onChange={(e) => setWorkflowId(e.target.value)}>
              <option value="">Select a workflow…</option>
              {webhookWorkflows.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name}
                </option>
              ))}
            </Select>
          </Field>
        </div>
      </Dialog>
    </div>
  );
}

type ScheduleT = { id: string; name: string; cron: string; timezone: string; target_type: string; target_id: string | null; target_name: string | null; payload: Record<string, unknown>; enabled: boolean; last_run_at: string | null; next_run_at: string | null; last_status: string | null; last_error: string | null };

function Schedules() {
  const schedules = useQuery({ queryKey: ["schedules"], queryFn: () => api<ScheduleT[]>("/schedules") });
  const workflows = useQuery({ queryKey: ["workflows"], queryFn: () => api<Workflow[]>("/workflows") });
  const agents = useQuery({ queryKey: ["agents"], queryFn: () => api<Agent[]>("/agents") });
  const empty = { name: "", cron: "0 8 * * 1-5", timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC", target_type: "workflow", target_id: "", payload: "{}", enabled: true };
  const [form, setForm] = useState<typeof empty & { id?: string }>(empty);
  const [open, setOpen] = useState(false);
  const save = useAction(
    () => {
      const body = { ...form, target_id: form.target_id || null, payload: JSON.parse(form.payload || "{}") };
      return form.id ? api(`/schedules/${form.id}`, { method: "PUT", body }) : api("/schedules", { method: "POST", body });
    },
    { success: "Schedule saved", invalidate: [["schedules"]], onSuccess: () => setOpen(false) },
  );
  const runNow = useAction((id: string) => api<{ detail: string }>(`/schedules/${id}/run`, { method: "POST" }), { success: (r) => `Started: ${r.detail}`, invalidate: [["schedules"]] });
  const remove = useAction((id: string) => api(`/schedules/${id}`, { method: "DELETE" }), { success: "Schedule deleted", invalidate: [["schedules"]] });
  return (
    <Card>
      <CardHeader
        title="Scheduled automation"
        description="Cron schedules evaluated by Nexus workers. They can start an n8n workflow, an agent run or a business report."
        actions={
          <RequireRole role="manager">
            <Button size="sm" variant="primary" onClick={() => (setForm(empty), setOpen(true))}>
              <Plus className="h-3.5 w-3.5" /> New schedule
            </Button>
          </RequireRole>
        }
      />
      {!schedules.data?.length ? (
        <EmptyState title="No schedules" description="n8n workflows can also contain their own Schedule Trigger (e.g. the daily business report)." />
      ) : (
        <Table>
          <thead>
            <tr>
              <Th>Name</Th>
              <Th>Cron</Th>
              <Th>Target</Th>
              <Th>Last run</Th>
              <Th>Next run</Th>
              <Th>Enabled</Th>
              <Th />
            </tr>
          </thead>
          <tbody>
            {schedules.data.map((s) => (
              <Tr key={s.id}>
                <Td className="font-medium">{s.name}</Td>
                <Td className="font-mono text-xs">
                  {s.cron} <span className="text-muted">({s.timezone})</span>
                </Td>
                <Td>
                  {titleCase(s.target_type)}: {s.target_name ?? "—"}
                </Td>
                <Td>{s.last_run_at ? <span className="flex items-center gap-2">{s.last_status && <StatusBadge status={s.last_status === "success" ? "success" : "error"} />} <span className="text-muted">{fmtRelative(s.last_run_at)}</span></span> : <span className="text-muted">Never</span>}</Td>
                <Td className="text-muted">{s.enabled ? fmtDate(s.next_run_at) : "—"}</Td>
                <Td>{s.enabled ? <Badge tone="good">On</Badge> : <Badge>Off</Badge>}</Td>
                <Td className="whitespace-nowrap text-right">
                  <RequireRole role="operator">
                    <Button size="sm" variant="ghost" onClick={() => runNow.mutate(s.id)}>
                      <Play className="h-3.5 w-3.5" /> Run now
                    </Button>
                  </RequireRole>
                  <RequireRole role="manager">
                    <Button size="sm" variant="ghost" onClick={() => (setForm({ ...s, target_id: s.target_id ?? "", payload: JSON.stringify(s.payload, null, 2) }), setOpen(true))}>
                      Edit
                    </Button>
                    <Button size="icon" variant="ghost" aria-label="Delete" onClick={() => confirm(`Delete schedule "${s.name}"?`) && remove.mutate(s.id)}>
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </RequireRole>
                </Td>
              </Tr>
            ))}
          </tbody>
        </Table>
      )}
      <Dialog
        open={open}
        onOpenChange={setOpen}
        title={form.id ? "Edit schedule" : "New schedule"}
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" loading={save.isPending} disabled={!form.name || (form.target_type !== "report" && !form.target_id)} onClick={() => save.mutate()}>
              Save
            </Button>
          </>
        }
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" className="sm:col-span-2">
            <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </Field>
          <Field label="Cron expression" hint="min hour day month weekday — e.g. 0 8 * * 1-5">
            <Input value={form.cron} onChange={(e) => setForm({ ...form, cron: e.target.value })} className="font-mono" />
          </Field>
          <Field label="Timezone">
            <Input value={form.timezone} onChange={(e) => setForm({ ...form, timezone: e.target.value })} />
          </Field>
          <Field label="Target">
            <Select value={form.target_type} onChange={(e) => setForm({ ...form, target_type: e.target.value, target_id: "" })}>
              <option value="workflow">n8n workflow</option>
              <option value="agent">Agent run</option>
              <option value="report">Business report</option>
            </Select>
          </Field>
          {form.target_type !== "report" && (
            <Field label={form.target_type === "workflow" ? "Workflow" : "Agent"}>
              <Select value={form.target_id} onChange={(e) => setForm({ ...form, target_id: e.target.value })}>
                <option value="">Select…</option>
                {form.target_type === "workflow"
                  ? workflows.data?.filter((w) => w.webhook_path).map((w) => <option key={w.id} value={w.id}>{w.name}</option>)
                  : agents.data?.filter((a) => !["email", "document"].includes(a.template)).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
              </Select>
            </Field>
          )}
          <Field label="Payload (JSON)" className="sm:col-span-2" hint={form.target_type === "agent" ? 'e.g. {"task": "Review open tasks and flag overdue ones"}' : form.target_type === "report" ? 'e.g. {"period_days": 7}' : "Sent to the workflow webhook"}>
            <Textarea value={form.payload} onChange={(e) => setForm({ ...form, payload: e.target.value })} rows={4} className="font-mono text-xs" />
          </Field>
          <label className="flex items-center gap-2 text-[13px]">
            <Switch checked={form.enabled} onCheckedChange={(v) => setForm({ ...form, enabled: v })} label="Enabled" /> Enabled
          </label>
        </div>
      </Dialog>
    </Card>
  );
}
