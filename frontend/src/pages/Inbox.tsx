import { useQuery } from "@tanstack/react-query";
import { Mail, Send } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { RequireRole } from "@/components/layout/AppShell";
import { Badge, PriorityBadge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Select, Textarea } from "@/components/ui/form";
import { EmptyState, ErrorState, LoadingBlock, PageHeader } from "@/components/ui/misc";
import { FilterBar, Pagination, Table, Td, Th, Tr } from "@/components/ui/table";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import type { Email, Page } from "@/lib/types";
import { fmtRelative, titleCase } from "@/lib/utils";

const CATEGORIES = ["inquiry", "support", "sales", "complaint", "invoice", "order", "meeting", "partnership", "spam", "other"];

export function InboxPage() {
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const [category, setCategory] = useState("");
  const [priority, setPriority] = useState("");
  const [offset, setOffset] = useState(0);
  const emails = useQuery({
    queryKey: ["emails", { q, category, priority, offset }],
    queryFn: () => api<Page<Email>>("/emails", { query: { q, category, priority, limit: 25, offset } }),
    refetchInterval: 20000,
  });
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ from: "", from_name: "", subject: "", body: "" });
  const send = useAction(() => api<{ n8n_execution_id: string }>("/emails/test", { method: "POST", body: form }), {
    success: (r) => `Delivered to the n8n intake workflow (execution ${r.n8n_execution_id}). The Email Agent is analysing it.`,
    invalidate: [["emails"], ["executions"]],
    onSuccess: () => setOpen(false),
  });

  return (
    <>
      <PageHeader
        title="Inbox"
        description="Emails received through the n8n intake workflow, classified and actioned by the Email & Communication Agent."
        actions={
          <RequireRole role="operator">
            <Button variant="primary" onClick={() => setOpen(true)}>
              <Send className="h-4 w-4" /> Send test email
            </Button>
          </RequireRole>
        }
      />
      <Card>
        <FilterBar>
          <Input value={q} onChange={(e) => (setQ(e.target.value), setOffset(0))} placeholder="Search subject, sender, summary…" className="w-72" />
          <Select value={category} onChange={(e) => (setCategory(e.target.value), setOffset(0))} className="w-40" aria-label="Category">
            <option value="">All categories</option>
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {titleCase(c)}
              </option>
            ))}
          </Select>
          <Select value={priority} onChange={(e) => (setPriority(e.target.value), setOffset(0))} className="w-36" aria-label="Priority">
            <option value="">All priorities</option>
            {["urgent", "high", "medium", "low"].map((p) => (
              <option key={p} value={p}>
                {titleCase(p)}
              </option>
            ))}
          </Select>
        </FilterBar>
        {emails.isLoading ? (
          <LoadingBlock />
        ) : emails.isError ? (
          <ErrorState error={emails.error} onRetry={() => emails.refetch()} />
        ) : !emails.data?.items.length ? (
          <EmptyState
            icon={<Mail className="h-5 w-5" />}
            title="No emails yet"
            description="Point your email provider's inbound webhook (or the optional IMAP workflow) at the n8n intake workflow, or send a test email."
          />
        ) : (
          <Table>
            <thead>
              <tr>
                <Th>From</Th>
                <Th>Subject & summary</Th>
                <Th>Category</Th>
                <Th>Priority</Th>
                <Th>Status</Th>
                <Th className="text-right">Received</Th>
              </tr>
            </thead>
            <tbody>
              {emails.data.items.map((e) => (
                <Tr key={e.id} onClick={() => navigate(`/inbox/${e.id}`)}>
                  <Td className="whitespace-nowrap">
                    <div className="font-medium">{e.from_name || e.from_address}</div>
                    {e.from_name && <div className="text-xs text-muted">{e.from_address}</div>}
                  </Td>
                  <Td className="max-w-lg">
                    <div className="truncate font-medium">{e.subject || "(no subject)"}</div>
                    <div className="truncate text-xs text-muted">{e.summary ?? "Awaiting analysis…"}</div>
                  </Td>
                  <Td>{e.category ? <Badge>{titleCase(e.category)}</Badge> : "—"}</Td>
                  <Td>
                    <PriorityBadge priority={e.priority} />
                  </Td>
                  <Td>
                    <div className="flex items-center gap-1.5">
                      <StatusBadge status={e.status} />
                      {e.has_draft && <Badge tone="accent">Draft</Badge>}
                    </div>
                  </Td>
                  <Td className="text-right whitespace-nowrap text-muted">{fmtRelative(e.received_at)}</Td>
                </Tr>
              ))}
            </tbody>
          </Table>
        )}
        {emails.data && <Pagination total={emails.data.total} limit={25} offset={offset} onChange={setOffset} />}
      </Card>
      <Dialog
        open={open}
        onOpenChange={setOpen}
        title="Send a test email"
        description="Posted to the n8n intake webhook exactly like an email provider would, so the whole pipeline runs: n8n → Email Agent → database → notifications."
        size="lg"
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" loading={send.isPending} disabled={!form.from || !form.subject || !form.body} onClick={() => send.mutate()}>
              Send
            </Button>
          </>
        }
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="From address">
            <Input type="email" value={form.from} onChange={(e) => setForm({ ...form, from: e.target.value })} placeholder="customer@company.com" />
          </Field>
          <Field label="From name">
            <Input value={form.from_name} onChange={(e) => setForm({ ...form, from_name: e.target.value })} />
          </Field>
          <Field label="Subject" className="sm:col-span-2">
            <Input value={form.subject} onChange={(e) => setForm({ ...form, subject: e.target.value })} />
          </Field>
          <Field label="Body" className="sm:col-span-2">
            <Textarea value={form.body} onChange={(e) => setForm({ ...form, body: e.target.value })} rows={8} />
          </Field>
        </div>
      </Dialog>
    </>
  );
}
