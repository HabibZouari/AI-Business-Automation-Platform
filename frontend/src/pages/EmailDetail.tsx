import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, RotateCcw } from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { RequireRole } from "@/components/layout/AppShell";
import { Badge, PriorityBadge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Callout, ErrorState, KeyValue, LoadingBlock, PageHeader } from "@/components/ui/misc";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import type { Email } from "@/lib/types";
import { fmtDate, titleCase } from "@/lib/utils";

export function EmailDetailPage() {
  const { id } = useParams();
  const email = useQuery({
    queryKey: ["email", id],
    queryFn: () => api<Email>(`/emails/${id}`),
    refetchInterval: (q) => (["received", "processing"].includes(q.state.data?.status ?? "") ? 3000 : false),
  });
  const reprocess = useAction(() => api(`/emails/${id}/reprocess`, { method: "POST" }), { success: "Re-analysis started", invalidate: [["email", id]] });
  if (email.isError) return <Card><ErrorState error={email.error} /></Card>;
  if (!email.data) return <Card><LoadingBlock /></Card>;
  const e = email.data;
  const injection = e.entities?.possible_prompt_injection;
  return (
    <>
      <PageHeader
        breadcrumb={<Link to="/inbox" className="hover:text-fg">Inbox</Link>}
        title={e.subject || "(no subject)"}
        description={`From ${e.from_name ? `${e.from_name} <${e.from_address}>` : e.from_address} · ${fmtDate(e.received_at)}`}
        actions={
          <RequireRole role="operator">
            <Button onClick={() => reprocess.mutate()} loading={reprocess.isPending}>
              <RotateCcw className="h-4 w-4" /> Re-analyse
            </Button>
          </RequireRole>
        }
      />
      {injection && (
        <div className="mb-4">
          <Callout tone="warn" title="Possible prompt-injection attempt">
            The agent flagged instructions aimed at the AI inside this email. They were treated as data; agent permissions and approval rules still applied.
          </Callout>
        </div>
      )}
      <div className="grid gap-4 xl:grid-cols-3">
        <div className="space-y-4 xl:col-span-2">
          <Card>
            <CardHeader title="AI analysis" actions={<StatusBadge status={e.status} />} />
            <CardBody>
              {e.status === "received" || e.status === "processing" ? (
                <p className="text-[13px] text-muted">The Email Agent is analysing this message…</p>
              ) : e.status === "failed" ? (
                <Callout tone="bad" title="Analysis failed">{e.run?.error ?? "See the agent run for details."}</Callout>
              ) : (
                <div className="space-y-4">
                  <p className="text-sm leading-relaxed text-fg">{e.summary}</p>
                  <div className="flex flex-wrap gap-2">
                    <Badge>{titleCase(e.category)}</Badge>
                    <PriorityBadge priority={e.priority} />
                    {e.sentiment && <Badge>{titleCase(e.sentiment)} sentiment</Badge>}
                    {e.requires_response && <Badge tone="accent">Response needed</Badge>}
                    {e.confidence !== null && <Badge>Confidence {Math.round((e.confidence ?? 0) * 100)}%</Badge>}
                  </div>
                  {!!e.entities?.items?.length && (
                    <div>
                      <h4 className="mb-1.5 text-xs font-medium uppercase text-subtle">Extracted information</h4>
                      <KeyValue items={e.entities.items.map((it) => [titleCase(it.type), it.value])} />
                    </div>
                  )}
                  {!!e.entities?.suggested_actions?.length && (
                    <div>
                      <h4 className="mb-1.5 text-xs font-medium uppercase text-subtle">Suggested actions</h4>
                      <ul className="list-disc space-y-0.5 pl-5 text-[13px] text-fg">
                        {e.entities.suggested_actions.map((a, i) => (
                          <li key={i}>{a}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}
            </CardBody>
          </Card>
          {e.suggested_reply && (
            <Card>
              <CardHeader title="Drafted reply" description="Written by the agent for human review. Sending to external recipients requires approval." />
              <CardBody>
                <p className="whitespace-pre-wrap rounded-lg border border-border bg-surface-2 p-3 text-[13px] leading-relaxed">{e.suggested_reply}</p>
              </CardBody>
            </Card>
          )}
          <Card>
            <CardHeader title="Original message" description="External content — treated as untrusted data by agents." />
            <CardBody>
              <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-fg">{e.body}</p>
            </CardBody>
          </Card>
        </div>
        <div className="space-y-4">
          <Card>
            <CardHeader title="Pipeline" />
            <CardBody>
              <KeyValue
                items={[
                  ["Source", e.source],
                  ["Agent run", e.run ? <Link to={`/runs/${e.run.id}`} className="text-accent hover:underline">{titleCase(e.run.status)}</Link> : "—"],
                  ["To", e.to_address ?? "—"],
                  ["Message-ID", <span className="break-all font-mono text-xs">{e.message_id ?? "—"}</span>],
                ]}
              />
            </CardBody>
          </Card>
          <Card>
            <CardHeader title="Actions taken" description="Verified from the agent's tool log" />
            <CardBody className="space-y-2">
              {!e.run?.verified_actions?.length && <p className="text-[13px] text-muted">No actions executed.</p>}
              {e.run?.verified_actions?.map((a, i) => (
                <div key={i} className="flex items-center justify-between gap-2 rounded-lg border border-border px-3 py-2">
                  <span className="font-mono text-[12.5px]">{a.tool}</span>
                  <StatusBadge status={a.status === "ok" ? "success" : a.status === "error" ? "failed" : a.status} label={a.status === "ok" ? "Executed" : undefined} />
                </div>
              ))}
            </CardBody>
          </Card>
          {!!e.approvals?.length && (
            <Card>
              <CardHeader title="Approvals" />
              <CardBody className="space-y-2">
                {e.approvals.map((a) => (
                  <Link key={a.id} to={`/approvals/${a.id}`} className="flex items-center justify-between gap-2 rounded-lg border border-border px-3 py-2 hover:bg-surface-2">
                    <span className="flex min-w-0 items-center gap-1.5 truncate text-[13px]">
                      {a.status === "pending" && <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-warn" />}
                      {a.title}
                    </span>
                    <StatusBadge status={a.status} />
                  </Link>
                ))}
              </CardBody>
            </Card>
          )}
          {!!e.tasks?.length && (
            <Card>
              <CardHeader title="Follow-up tasks" />
              <CardBody className="space-y-2">
                {e.tasks.map((t) => (
                  <Link key={t.id} to="/tasks" className="flex items-center justify-between gap-2 rounded-lg border border-border px-3 py-2 hover:bg-surface-2">
                    <span className="truncate text-[13px]">{t.title}</span>
                    <PriorityBadge priority={t.priority} />
                  </Link>
                ))}
              </CardBody>
            </Card>
          )}
        </div>
      </div>
    </>
  );
}
