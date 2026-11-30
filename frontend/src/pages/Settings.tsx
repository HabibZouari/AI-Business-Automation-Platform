import { useQuery } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { RequireRole } from "@/components/layout/AppShell";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Select, Switch, Textarea } from "@/components/ui/form";
import { Code, EmptyState, ErrorState, LoadingBlock, PageHeader, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/misc";
import { FilterBar, Table, Td, Th, Tr } from "@/components/ui/table";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useAction } from "@/lib/hooks";
import type { ApprovalRule, User } from "@/lib/types";
import { fmtDate, fmtRelative, titleCase } from "@/lib/utils";

export function SettingsPage() {
  const { can } = useAuth();
  return (
    <>
      <PageHeader title="Settings" description="Platform configuration, users and permissions, approval rules and the audit trail." />
      <Tabs defaultValue="general">
        <TabsList>
          <TabsTrigger value="general">General</TabsTrigger>
          <TabsTrigger value="rules">Approval rules</TabsTrigger>
          {can("admin") && <TabsTrigger value="users">Users & roles</TabsTrigger>}
          {can("admin") && <TabsTrigger value="audit">Audit log</TabsTrigger>}
        </TabsList>
        <TabsContent value="general">
          <General />
        </TabsContent>
        <TabsContent value="rules">
          <Rules />
        </TabsContent>
        {can("admin") && (
          <TabsContent value="users">
            <Users />
          </TabsContent>
        )}
        {can("admin") && (
          <TabsContent value="audit">
            <Audit />
          </TabsContent>
        )}
      </Tabs>
    </>
  );
}

type SettingsT = {
  time_saved_baselines: Record<string, number>;
  internal_email_domains: { domains: string[] };
  notification_recipients: { emails: string[] };
  anomaly_detection: { z_threshold: number; min_points: number; lookback_days: number };
};

function General() {
  const { can } = useAuth();
  const settings = useQuery({ queryKey: ["settings"], queryFn: () => api<SettingsT>("/settings") });
  const [s, setS] = useState<SettingsT | null>(null);
  useEffect(() => {
    if (settings.data) setS(settings.data);
  }, [settings.data]);
  const save = useAction((key: keyof SettingsT) => api(`/settings/${key}`, { method: "PUT", body: s![key] }), { success: "Saved", invalidate: [["settings"], ["dashboard"]] });
  if (!s) return <Card><LoadingBlock /></Card>;
  const admin = can("admin");
  const section = (key: keyof SettingsT, title: string, description: string, body: React.ReactNode) => (
    <Card>
      <CardHeader title={title} description={description} actions={admin && <Button size="sm" variant="primary" loading={save.isPending && save.variables === key} onClick={() => save.mutate(key)}>Save</Button>} />
      <CardBody>
        <fieldset disabled={!admin}>{body}</fieldset>
      </CardBody>
    </Card>
  );
  return (
    <div className="grid gap-4 xl:grid-cols-2">
      {section(
        "internal_email_domains",
        "Internal email domains",
        "Emails sent by agents to these domains do not need approval; everything else is external.",
        <Field label="Domains (one per line)">
          <Textarea rows={4} value={s.internal_email_domains.domains.join("\n")} onChange={(e) => setS({ ...s, internal_email_domains: { domains: e.target.value.split("\n").map((d) => d.trim()).filter(Boolean) } })} className="font-mono text-xs" />
        </Field>,
      )}
      {section(
        "notification_recipients",
        "Notification recipients",
        "Mailbox(es) that n8n workflows notify about urgent emails, approval requests, reports and alerts. Re-install the workflow pack after changing.",
        <Field label="Email addresses (one per line)">
          <Textarea rows={4} value={s.notification_recipients.emails.join("\n")} onChange={(e) => setS({ ...s, notification_recipients: { emails: e.target.value.split("\n").map((d) => d.trim()).filter(Boolean) } })} className="font-mono text-xs" />
        </Field>,
      )}
      {section(
        "time_saved_baselines",
        "Time-saved baselines",
        "Minutes of manual work each automated unit replaces. Used only for the estimated time-saved metric.",
        <div className="grid gap-3 sm:grid-cols-2">
          {Object.entries(s.time_saved_baselines).map(([k, v]) => (
            <Field key={k} label={`${titleCase(k)} (min)`}>
              <Input type="number" min={0} value={v} onChange={(e) => setS({ ...s, time_saved_baselines: { ...s.time_saved_baselines, [k]: Number(e.target.value) } })} />
            </Field>
          ))}
        </div>,
      )}
      {section(
        "anomaly_detection",
        "Anomaly detection",
        "A day is anomalous when it deviates from the trailing median by more than the threshold (robust z-score).",
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Z threshold">
            <Input type="number" step="0.1" value={s.anomaly_detection.z_threshold} onChange={(e) => setS({ ...s, anomaly_detection: { ...s.anomaly_detection, z_threshold: Number(e.target.value) } })} />
          </Field>
          <Field label="Min. history (days)">
            <Input type="number" value={s.anomaly_detection.min_points} onChange={(e) => setS({ ...s, anomaly_detection: { ...s.anomaly_detection, min_points: Number(e.target.value) } })} />
          </Field>
          <Field label="Lookback (days)">
            <Input type="number" value={s.anomaly_detection.lookback_days} onChange={(e) => setS({ ...s, anomaly_detection: { ...s.anomaly_detection, lookback_days: Number(e.target.value) } })} />
          </Field>
        </div>,
      )}
    </div>
  );
}

const OPS = ["eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains", "exists"];
const FIELD_HINTS: Record<string, string> = {
  send_email: "Fields: is_external, recipient, recipient_domain",
  trigger_workflow: "Fields: workflow_key, workflow_risk",
  approve_document: "Fields: doc_type, total, currency, has_errors",
  update_record: "Fields: record_type, new_status",
  call_external_api: "Fields: method",
};

function parseValue(raw: string): unknown {
  try {
    return JSON.parse(raw);
  } catch {
    return raw;
  }
}

function Rules() {
  const { can } = useAuth();
  const rules = useQuery({ queryKey: ["approval-rules"], queryFn: () => api<{ rules: ApprovalRule[]; action_types: Record<string, string> }>("/approval-rules") });
  const empty = { name: "", description: "", action_type: "send_email", conditions: [] as { field: string; op: string; value: string }[], required_role: "manager", enabled: true, priority: 100, expires_hours: 72 };
  const [form, setForm] = useState<typeof empty & { id?: string }>(empty);
  const [open, setOpen] = useState(false);
  const save = useAction(
    () => {
      const body = { ...form, conditions: form.conditions.map((c) => ({ ...c, value: parseValue(c.value) })) };
      return form.id ? api(`/approval-rules/${form.id}`, { method: "PUT", body }) : api("/approval-rules", { method: "POST", body });
    },
    { success: "Rule saved", invalidate: [["approval-rules"]], onSuccess: () => setOpen(false) },
  );
  const toggle = useAction((r: ApprovalRule) => api(`/approval-rules/${r.id}`, { method: "PUT", body: { ...r, enabled: !r.enabled } }), { invalidate: [["approval-rules"]] });
  const remove = useAction((id: string) => api(`/approval-rules/${id}`, { method: "DELETE" }), { success: "Rule deleted", invalidate: [["approval-rules"]] });
  const admin = can("admin");
  return (
    <Card>
      <CardHeader
        title="Approval rules"
        description="Evaluated server-side, in priority order, for every sensitive action from agents, workflows or users. The first matching enabled rule requires a human decision."
        actions={
          <RequireRole role="admin">
            <Button size="sm" variant="primary" onClick={() => (setForm(empty), setOpen(true))}>
              <Plus className="h-3.5 w-3.5" /> New rule
            </Button>
          </RequireRole>
        }
      />
      {rules.isLoading ? <LoadingBlock /> : rules.isError ? <ErrorState error={rules.error} /> : !rules.data?.rules.length ? <EmptyState title="No rules — no action requires approval" /> : (
        <Table>
          <thead>
            <tr>
              <Th>Priority</Th>
              <Th>Rule</Th>
              <Th>Action</Th>
              <Th>Conditions</Th>
              <Th>Approver</Th>
              <Th>Enabled</Th>
              <Th />
            </tr>
          </thead>
          <tbody>
            {rules.data.rules.map((r) => (
              <Tr key={r.id}>
                <Td className="tabular">{r.priority}</Td>
                <Td className="max-w-sm">
                  <div className="font-medium">{r.name}</div>
                  <div className="text-xs text-muted">{r.description}</div>
                </Td>
                <Td>
                  <Badge>{titleCase(r.action_type)}</Badge>
                </Td>
                <Td className="font-mono text-xs">{r.conditions.length ? r.conditions.map((c) => `${c.field} ${c.op} ${JSON.stringify(c.value)}`).join(" AND ") : "always"}</Td>
                <Td>{titleCase(r.required_role)}+</Td>
                <Td>
                  <Switch checked={r.enabled} disabled={!admin} onCheckedChange={() => toggle.mutate(r)} label="Enabled" />
                </Td>
                <Td className="whitespace-nowrap text-right">
                  <RequireRole role="admin">
                    <Button size="sm" variant="ghost" onClick={() => (setForm({ ...r, conditions: r.conditions.map((c) => ({ ...c, value: JSON.stringify(c.value) })) }), setOpen(true))}>
                      Edit
                    </Button>
                    <Button size="icon" variant="ghost" aria-label="Delete rule" onClick={() => confirm(`Delete rule "${r.name}"?`) && remove.mutate(r.id)}>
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
        title={form.id ? "Edit approval rule" : "New approval rule"}
        size="lg"
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" loading={save.isPending} disabled={form.name.length < 3} onClick={() => save.mutate()}>
              Save rule
            </Button>
          </>
        }
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" className="sm:col-span-2">
            <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </Field>
          <Field label="Description" className="sm:col-span-2">
            <Input value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
          </Field>
          <Field label="Action type" hint={FIELD_HINTS[form.action_type]}>
            <Select value={form.action_type} onChange={(e) => setForm({ ...form, action_type: e.target.value })}>
              {Object.entries(rules.data?.action_types ?? {}).map(([k, v]) => (
                <option key={k} value={k}>
                  {titleCase(k)} — {v}
                </option>
              ))}
              <option value="*">Any action</option>
            </Select>
          </Field>
          <Field label="Approver role">
            <Select value={form.required_role} onChange={(e) => setForm({ ...form, required_role: e.target.value })}>
              <option value="operator">Operator or higher</option>
              <option value="manager">Manager or higher</option>
              <option value="admin">Admin only</option>
            </Select>
          </Field>
          <Field label="Priority" hint="Lower runs first">
            <Input type="number" value={form.priority} onChange={(e) => setForm({ ...form, priority: Number(e.target.value) })} />
          </Field>
          <Field label="Expires after (hours)">
            <Input type="number" value={form.expires_hours} onChange={(e) => setForm({ ...form, expires_hours: Number(e.target.value) })} />
          </Field>
          <div className="sm:col-span-2">
            <div className="mb-1.5 flex items-center justify-between">
              <span className="text-[13px] font-medium">Conditions (all must match)</span>
              <Button size="sm" variant="ghost" onClick={() => setForm({ ...form, conditions: [...form.conditions, { field: "", op: "eq", value: "" }] })}>
                <Plus className="h-3.5 w-3.5" /> Condition
              </Button>
            </div>
            {!form.conditions.length && <p className="text-xs text-muted">No conditions: every action of this type requires approval.</p>}
            <div className="space-y-2">
              {form.conditions.map((c, i) => (
                <div key={i} className="flex gap-2">
                  <Input placeholder="field" value={c.field} onChange={(e) => setForm({ ...form, conditions: form.conditions.map((x, j) => (j === i ? { ...x, field: e.target.value } : x)) })} className="font-mono text-xs" />
                  <Select value={c.op} onChange={(e) => setForm({ ...form, conditions: form.conditions.map((x, j) => (j === i ? { ...x, op: e.target.value } : x)) })} className="w-32">
                    {OPS.map((o) => (
                      <option key={o}>{o}</option>
                    ))}
                  </Select>
                  <Input placeholder='value (JSON, e.g. true, 1000, ["invoice"])' value={c.value} onChange={(e) => setForm({ ...form, conditions: form.conditions.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)) })} className="font-mono text-xs" />
                  <Button size="icon" variant="ghost" aria-label="Remove condition" onClick={() => setForm({ ...form, conditions: form.conditions.filter((_, j) => j !== i) })}>
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </div>
              ))}
            </div>
          </div>
          <label className="flex items-center gap-2 text-[13px]">
            <Switch checked={form.enabled} onCheckedChange={(v) => setForm({ ...form, enabled: v })} label="Enabled" /> Enabled
          </label>
        </div>
      </Dialog>
    </Card>
  );
}

function Users() {
  const { user: me } = useAuth();
  const users = useQuery({ queryKey: ["users"], queryFn: () => api<User[]>("/users") });
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ email: "", full_name: "", password: "", role: "operator" });
  const create = useAction(() => api("/users", { method: "POST", body: form }), { success: "User created", invalidate: [["users"]], onSuccess: () => (setOpen(false), setForm({ email: "", full_name: "", password: "", role: "operator" })) });
  const update = useAction(({ id, ...body }: { id: string; role?: string; is_active?: boolean }) => api(`/users/${id}`, { method: "PATCH", body }), { success: "User updated", invalidate: [["users"]] });
  return (
    <Card>
      <CardHeader
        title="Users & roles"
        description="Viewer: read-only · Operator: run agents and workflows, upload, manage tasks · Manager: approvals, agents, rules for workflows · Admin: integrations, users, approval rules."
        actions={
          <Button size="sm" variant="primary" onClick={() => setOpen(true)}>
            <Plus className="h-3.5 w-3.5" /> Add user
          </Button>
        }
      />
      {users.isLoading ? <LoadingBlock /> : (
        <Table>
          <thead>
            <tr>
              <Th>User</Th>
              <Th>Role</Th>
              <Th>Status</Th>
              <Th>Last sign-in</Th>
              <Th />
            </tr>
          </thead>
          <tbody>
            {users.data?.map((u) => (
              <Tr key={u.id}>
                <Td>
                  <div className="font-medium">{u.full_name}</div>
                  <div className="text-xs text-muted">{u.email}</div>
                </Td>
                <Td>
                  <Select value={u.role} disabled={u.id === me?.id} onChange={(e) => update.mutate({ id: u.id, role: e.target.value })} className="h-7 w-32 text-xs" aria-label="Role">
                    {["viewer", "operator", "manager", "admin"].map((r) => (
                      <option key={r} value={r}>
                        {titleCase(r)}
                      </option>
                    ))}
                  </Select>
                </Td>
                <Td>
                  <StatusBadge status={u.is_active ? "active" : "inactive"} />
                </Td>
                <Td className="text-muted">{u.last_login_at ? fmtRelative(u.last_login_at) : "Never"}</Td>
                <Td className="text-right">
                  {u.id !== me?.id && (
                    <Button size="sm" variant={u.is_active ? "danger-ghost" : "ghost"} onClick={() => update.mutate({ id: u.id, is_active: !u.is_active })}>
                      {u.is_active ? "Deactivate" : "Reactivate"}
                    </Button>
                  )}
                </Td>
              </Tr>
            ))}
          </tbody>
        </Table>
      )}
      <Dialog
        open={open}
        onOpenChange={setOpen}
        title="Add user"
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" loading={create.isPending} disabled={!form.email || !form.full_name || form.password.length < 10} onClick={() => create.mutate()}>
              Create user
            </Button>
          </>
        }
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Full name">
            <Input value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} />
          </Field>
          <Field label="Email">
            <Input type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
          </Field>
          <Field label="Initial password" hint="At least 10 characters; share it securely.">
            <Input type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} autoComplete="new-password" />
          </Field>
          <Field label="Role">
            <Select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
              {["viewer", "operator", "manager", "admin"].map((r) => (
                <option key={r} value={r}>
                  {titleCase(r)}
                </option>
              ))}
            </Select>
          </Field>
        </div>
      </Dialog>
    </Card>
  );
}

type AuditItem = { id: string; created_at: string; actor_type: string; actor: string | null; action: string; resource_type: string | null; resource_id: string | null; details: Record<string, unknown>; ip: string | null };

function Audit() {
  const [action, setAction] = useState("");
  const [actor, setActor] = useState("");
  const [selected, setSelected] = useState<AuditItem | null>(null);
  const logs = useQuery({ queryKey: ["audit", action, actor], queryFn: () => api<{ items: AuditItem[]; total: number }>("/audit-logs", { query: { action, actor, limit: 200 } }) });
  return (
    <Card>
      <FilterBar>
        <Input value={action} onChange={(e) => setAction(e.target.value)} placeholder="Action prefix (e.g. approval, auth.)" className="w-64" />
        <Input value={actor} onChange={(e) => setActor(e.target.value)} placeholder="Actor" className="w-56" />
        <span className="ml-auto text-xs text-muted">{logs.data?.total ?? 0} entries</span>
      </FilterBar>
      {logs.isLoading ? <LoadingBlock /> : (
        <Table>
          <thead>
            <tr>
              <Th>When</Th>
              <Th>Actor</Th>
              <Th>Action</Th>
              <Th>Resource</Th>
              <Th>IP</Th>
            </tr>
          </thead>
          <tbody>
            {logs.data?.items.map((l) => (
              <Tr key={l.id} onClick={() => setSelected(l)}>
                <Td className="whitespace-nowrap text-muted">{fmtDate(l.created_at)}</Td>
                <Td>
                  {l.actor ?? "—"} <span className="text-xs text-subtle">({l.actor_type})</span>
                </Td>
                <Td className="font-mono text-xs">{l.action}</Td>
                <Td className="text-xs text-muted">{l.resource_type ? `${l.resource_type} ${l.resource_id?.slice(0, 8) ?? ""}` : "—"}</Td>
                <Td className="text-xs text-muted">{l.ip ?? "—"}</Td>
              </Tr>
            ))}
          </tbody>
        </Table>
      )}
      <Dialog open={!!selected} onOpenChange={(o) => !o && setSelected(null)} title={selected?.action ?? ""} description={selected ? `${selected.actor ?? selected.actor_type} · ${fmtDate(selected.created_at)}` : undefined}>
        <Code>{JSON.stringify(selected?.details ?? {}, null, 2)}</Code>
      </Dialog>
    </Card>
  );
}
