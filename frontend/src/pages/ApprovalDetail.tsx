import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, Clock, XCircle } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Badge, RiskBadge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Field, Textarea } from "@/components/ui/form";
import { Callout, Code, ErrorState, KeyValue, LoadingBlock, PageHeader } from "@/components/ui/misc";
import { api } from "@/lib/api";
import { useAuth, type Role } from "@/lib/auth";
import { useAction } from "@/lib/hooks";
import type { Approval } from "@/lib/types";
import { fmtDate, fmtRelative, titleCase } from "@/lib/utils";

const REF_LINK: Record<string, (id: string) => string> = {
  email: (id) => `/inbox/${id}`,
  document: (id) => `/documents/${id}`,
  knowledge: () => `/knowledge`,
};

export function ApprovalDetailPage() {
  const { id } = useParams();
  const { can } = useAuth();
  const approval = useQuery({ queryKey: ["approval", id], queryFn: () => api<Approval>(`/approvals/${id}`), refetchInterval: (q) => (q.state.data?.status === "approved" && !q.state.data.execution_status ? 3000 : false) });
  const [note, setNote] = useState("");
  const decide = useAction((approved: boolean) => api(`/approvals/${id}/decide`, { method: "POST", body: { approved, note } }), {
    success: "Decision recorded",
    invalidate: [["approval", id], ["approvals"], ["dashboard"]],
  });
  if (approval.isError) return <Card><ErrorState error={approval.error} /></Card>;
  if (!approval.data) return <Card><LoadingBlock /></Card>;
  const a = approval.data;
  const allowed = can(a.required_role as Role);
  const args = a.payload?.args;

  return (
    <>
      <PageHeader
        breadcrumb={<Link to="/approvals" className="hover:text-fg">Approvals</Link>}
        title={a.title}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <StatusBadge status={a.status} /> <Badge>{titleCase(a.action_type)}</Badge> <RiskBadge risk={a.risk_level} /> Requested by {a.requested_by} · {fmtRelative(a.created_at)}
          </span>
        }
      />
      <div className="grid gap-4 xl:grid-cols-3">
        <div className="space-y-4 xl:col-span-2">
          <Card>
            <CardHeader title="Proposed action" description="Exactly what will be executed if approved" />
            <CardBody className="space-y-3">
              <p className="whitespace-pre-wrap rounded-lg border border-border bg-surface-2 p-3 text-[13px] leading-relaxed text-fg">{a.summary}</p>
              {args && (
                <details>
                  <summary className="cursor-pointer text-xs text-muted">Tool call parameters</summary>
                  <Code className="mt-2">{JSON.stringify(args, null, 2)}</Code>
                </details>
              )}
            </CardBody>
          </Card>
          <Card>
            <CardHeader title="AI explanation" description="Reasoning summary provided with the request" />
            <CardBody>
              <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-fg">{a.reasoning || "No reasoning provided."}</p>
            </CardBody>
          </Card>
          {a.status === "pending" ? (
            <Card>
              <CardHeader title="Your decision" description={allowed ? undefined : `Requires the ${a.required_role} role or higher.`} />
              <CardBody className="space-y-3">
                {a.expires_at && (
                  <p className="flex items-center gap-1.5 text-xs text-muted">
                    <Clock className="h-3.5 w-3.5" /> Expires {fmtDate(a.expires_at)}
                  </p>
                )}
                <Field label="Note (optional, recorded in the audit log)">
                  <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} disabled={!allowed} />
                </Field>
                <div className="flex justify-end gap-2">
                  <Button variant="danger" disabled={!allowed} loading={decide.isPending && decide.variables === false} onClick={() => decide.mutate(false)}>
                    <XCircle className="h-4 w-4" /> Reject
                  </Button>
                  <Button variant="primary" disabled={!allowed} loading={decide.isPending && decide.variables === true} onClick={() => decide.mutate(true)}>
                    <CheckCircle2 className="h-4 w-4" /> Approve & execute
                  </Button>
                </div>
              </CardBody>
            </Card>
          ) : (
            <Card>
              <CardHeader title="Decision" />
              <CardBody className="space-y-3">
                <KeyValue
                  items={[
                    ["Status", <StatusBadge status={a.status} />],
                    ["Decided by", a.decided_by ? `${a.decided_by.name} (${a.decided_by.email})` : a.status === "expired" ? "Expired automatically" : "—"],
                    ["Decided", fmtDate(a.decided_at)],
                    ["Note", a.decision_note ?? "—"],
                    ["Execution", a.execution_status ? <StatusBadge status={a.execution_status} /> : a.status === "approved" ? "In progress…" : "Not executed"],
                  ]}
                />
                {a.execution_result && <Code>{JSON.stringify(a.execution_result, null, 2)}</Code>}
              </CardBody>
            </Card>
          )}
        </div>
        <div className="space-y-4">
          {a.rule && (
            <Card>
              <CardHeader title="Why approval is required" />
              <CardBody>
                <p className="text-[13px] font-medium">{a.rule.name}</p>
                <p className="mt-1 text-xs text-muted">{a.rule.description}</p>
                {a.payload?.policy && <Code className="mt-2">{JSON.stringify(a.payload.policy, null, 2)}</Code>}
              </CardBody>
            </Card>
          )}
          <Card>
            <CardHeader title="Source information" />
            <CardBody className="space-y-2">
              {a.run && (
                <Link to={`/runs/${a.run.id}`} className="flex items-center justify-between rounded-lg border border-border px-3 py-2 hover:bg-surface-2">
                  <span className="text-[13px]">Agent run · {a.run.agent}</span>
                  <StatusBadge status={a.run.status} />
                </Link>
              )}
              {a.source_refs.map((r, i) => {
                const link = REF_LINK[r.type]?.(r.id);
                const body = (
                  <span className="flex items-center gap-2 text-[13px]">
                    <Badge>{r.type}</Badge>
                    <span className="truncate">{r.label}</span>
                  </span>
                );
                return link ? (
                  <Link key={i} to={link} className="block rounded-lg border border-border px-3 py-2 hover:bg-surface-2">
                    {body}
                  </Link>
                ) : (
                  <div key={i} className="rounded-lg border border-border px-3 py-2">
                    {body}
                  </div>
                );
              })}
              {!a.run && !a.source_refs.length && <p className="text-[13px] text-muted">No linked sources.</p>}
            </CardBody>
          </Card>
          {a.status === "approved" && a.agent_run_id && (
            <Callout tone="info" title="The agent run resumes after approval">
              The run continues from its saved checkpoint and executes the approved action.
            </Callout>
          )}
        </div>
      </div>
    </>
  );
}
