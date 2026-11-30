import { useQuery } from "@tanstack/react-query";
import { Bot, CheckSquare, Mail, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { RequireRole } from "@/components/layout/AppShell";
import { Badge, PriorityBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Select, Textarea } from "@/components/ui/form";
import { EmptyState, ErrorState, LoadingBlock, PageHeader } from "@/components/ui/misc";
import { FilterBar, Table, Td, Th, Tr } from "@/components/ui/table";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useAction } from "@/lib/hooks";
import type { Task } from "@/lib/types";
import { cn, fmtDate, fmtRelative, titleCase } from "@/lib/utils";

export function TasksPage() {
  const { can } = useAuth();
  const [status, setStatus] = useState("open,in_progress");
  const tasks = useQuery({ queryKey: ["tasks", status], queryFn: () => api<{ items: Task[]; counts: Record<string, number> }>("/tasks", { query: { status } }) });
  const update = useAction(({ id, ...body }: { id: string; status?: string }) => api(`/tasks/${id}`, { method: "PATCH", body }), { invalidate: [["tasks"], ["dashboard"]] });
  const remove = useAction((id: string) => api(`/tasks/${id}`, { method: "DELETE" }), { success: "Task deleted", invalidate: [["tasks"]] });
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ title: "", description: "", priority: "medium", due_date: "" });
  const create = useAction(() => api("/tasks", { method: "POST", body: { ...form, due_date: form.due_date ? new Date(form.due_date).toISOString() : null } }), {
    success: "Task created",
    invalidate: [["tasks"]],
    onSuccess: () => (setOpen(false), setForm({ title: "", description: "", priority: "medium", due_date: "" })),
  });
  const counts = tasks.data?.counts ?? {};
  return (
    <>
      <PageHeader
        title="Tasks"
        description="Follow-up work created by agents (e.g. from emails) and by the team."
        actions={
          <RequireRole role="operator">
            <Button variant="primary" onClick={() => setOpen(true)}>
              <Plus className="h-4 w-4" /> New task
            </Button>
          </RequireRole>
        }
      />
      <Card>
        <FilterBar>
          <Select value={status} onChange={(e) => setStatus(e.target.value)} className="w-48" aria-label="Status">
            <option value="open,in_progress">Open & in progress</option>
            <option value="done">Done</option>
            <option value="cancelled">Cancelled</option>
            <option value="">All</option>
          </Select>
          <span className="ml-auto text-xs text-muted">
            {counts.open ?? 0} open · {counts.in_progress ?? 0} in progress · {counts.done ?? 0} done
          </span>
        </FilterBar>
        {tasks.isLoading ? (
          <LoadingBlock />
        ) : tasks.isError ? (
          <ErrorState error={tasks.error} />
        ) : !tasks.data?.items.length ? (
          <EmptyState icon={<CheckSquare className="h-5 w-5" />} title="No tasks" />
        ) : (
          <Table>
            <thead>
              <tr>
                <Th>Task</Th>
                <Th>Priority</Th>
                <Th>Source</Th>
                <Th>Due</Th>
                <Th>Status</Th>
                <Th className="text-right">Created</Th>
                <Th />
              </tr>
            </thead>
            <tbody>
              {tasks.data.items.map((t) => (
                <Tr key={t.id}>
                  <Td className="max-w-lg">
                    <div className={cn("font-medium", t.status === "done" && "text-muted line-through")}>{t.title}</div>
                    {t.description && <div className="line-clamp-2 text-xs text-muted">{t.description}</div>}
                  </Td>
                  <Td>
                    <PriorityBadge priority={t.priority} />
                  </Td>
                  <Td>
                    <div className="flex items-center gap-1.5">
                      {t.source === "agent" ? (
                        <Badge tone="accent" icon={<Bot className="h-3 w-3" />}>
                          Agent
                        </Badge>
                      ) : (
                        <Badge>{titleCase(t.source)}</Badge>
                      )}
                      {t.email_id && (
                        <Link to={`/inbox/${t.email_id}`} className="text-muted hover:text-fg" aria-label="Related email">
                          <Mail className="h-3.5 w-3.5" />
                        </Link>
                      )}
                      {t.agent_run_id && (
                        <Link to={`/runs/${t.agent_run_id}`} className="text-xs text-accent hover:underline">
                          run
                        </Link>
                      )}
                    </div>
                  </Td>
                  <Td className={cn("whitespace-nowrap", t.due_date && new Date(t.due_date) < new Date() && t.status !== "done" ? "text-bad" : "text-muted")}>{t.due_date ? fmtDate(t.due_date, false) : "—"}</Td>
                  <Td>
                    <Select value={t.status} disabled={!can("operator")} onChange={(e) => update.mutate({ id: t.id, status: e.target.value })} className="h-7 w-32 text-xs" aria-label="Task status">
                      <option value="open">Open</option>
                      <option value="in_progress">In progress</option>
                      <option value="done">Done</option>
                      <option value="cancelled">Cancelled</option>
                    </Select>
                  </Td>
                  <Td className="text-right whitespace-nowrap text-muted">{fmtRelative(t.created_at)}</Td>
                  <Td className="text-right">
                    <RequireRole role="operator">
                      <Button size="icon" variant="ghost" aria-label="Delete" onClick={() => confirm("Delete this task?") && remove.mutate(t.id)}>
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
        title="New task"
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" disabled={form.title.length < 3} loading={create.isPending} onClick={() => create.mutate()}>
              Create
            </Button>
          </>
        }
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Title" className="sm:col-span-2">
            <Input value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} autoFocus />
          </Field>
          <Field label="Description" className="sm:col-span-2">
            <Textarea value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} rows={3} />
          </Field>
          <Field label="Priority">
            <Select value={form.priority} onChange={(e) => setForm({ ...form, priority: e.target.value })}>
              {["low", "medium", "high", "urgent"].map((p) => (
                <option key={p} value={p}>
                  {titleCase(p)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Due date">
            <Input type="date" value={form.due_date} onChange={(e) => setForm({ ...form, due_date: e.target.value })} />
          </Field>
        </div>
      </Dialog>
    </>
  );
}
