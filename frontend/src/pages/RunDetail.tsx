import { useQuery } from "@tanstack/react-query";
import { Ban, Brain, ChevronRight, CircleDot, RotateCcw, ShieldCheck, Wrench } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { RequireRole } from "@/components/layout/AppShell";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Callout, Code, ErrorState, KeyValue, LoadingBlock, PageHeader } from "@/components/ui/misc";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import type { RunDetail, Step, VerifiedAction } from "@/lib/types";
import { cn, fmtDate, fmtDuration, fmtNumber, titleCase } from "@/lib/utils";
import { runSummary } from "./runsTable";

const STEP_ICON: Record<string, typeof Brain> = { llm: Brain, tool: Wrench, approval: ShieldCheck, system: CircleDot, node: CircleDot };

function StepRow({ step }: { step: Step }) {
  const [open, setOpen] = useState(false);
  const Icon = STEP_ICON[step.type] ?? CircleDot;
  const content = step.output?.content as string | undefined;
  const preview =
    step.type === "llm"
      ? step.output?.tool_calls?.length
        ? `Requested ${step.output.tool_calls.map((c: { name: string }) => c.name).join(", ")}`
        : (step.output?.content ?? step.output?.error ?? "").toString().slice(0, 160)
      : step.type === "approval"
        ? "Paused for human approval"
        : step.status === "error" || step.status === "rejected"
          ? (() => {
              try {
                const parsed = JSON.parse(content ?? "{}");
                return parsed.error ?? parsed.message ?? "";
              } catch {
                return "";
              }
            })()
          : "";
  return (
    <li className="relative pl-8">
      <span className={cn("absolute left-0 top-1 flex h-6 w-6 items-center justify-center rounded-full border bg-surface", step.status === "error" ? "border-bad/40 text-bad" : step.status === "pending" || step.status === "rejected" ? "border-warn/40 text-warn" : "border-border text-muted")}>
        <Icon className="h-3.5 w-3.5" />
      </span>
      <button onClick={() => setOpen(!open)} className="flex w-full items-start justify-between gap-3 rounded-md py-1 text-left hover:bg-surface-2/60">
        <span className="min-w-0">
          <span className="flex items-center gap-2 text-[13px]">
            <span className="font-medium text-fg">{step.type === "llm" ? `Reasoning · ${step.name}` : step.type === "tool" ? step.name : titleCase(step.name)}</span>
            <Badge tone={step.type === "tool" ? "accent" : "neutral"}>{step.type}</Badge>
            {step.status !== "ok" && <StatusBadge status={step.status === "error" ? "failed" : step.status} />}
          </span>
          {preview && <span className="mt-0.5 block truncate text-xs text-muted">{preview}</span>}
        </span>
        <span className="flex shrink-0 items-center gap-2 text-[11px] text-subtle">
          {step.duration_ms !== null && fmtDuration(step.duration_ms / 1000)}
          <ChevronRight className={cn("h-3.5 w-3.5 transition-transform", open && "rotate-90")} />
        </span>
      </button>
      {open && (
        <div className="mt-2 grid gap-2 pb-2 lg:grid-cols-2">
          {step.input && (
            <div>
              <div className="mb-1 text-[11px] font-medium uppercase text-subtle">Input</div>
              <Code>{JSON.stringify(step.input, null, 2)}</Code>
            </div>
          )}
          {step.output && (
            <div>
              <div className="mb-1 text-[11px] font-medium uppercase text-subtle">Output</div>
              <Code>{JSON.stringify(step.output.result ?? step.output, null, 2)}</Code>
            </div>
          )}
        </div>
      )}
    </li>
  );
}

function VerifiedActions({ actions }: { actions: VerifiedAction[] }) {
  if (!actions?.length) return <p className="text-[13px] text-muted">The agent did not execute any tools.</p>;
  return (
    <ul className="space-y-2">
      {actions.map((a, i) => (
        <li key={i} className="flex items-start justify-between gap-3 rounded-lg border border-border px-3 py-2">
          <span className="min-w-0">
            <span className="font-mono text-[12.5px] text-fg">{a.tool}</span>
            {a.error && <span className="block text-xs text-bad">{a.error}</span>}
            {a.result && <span className="block truncate text-xs text-muted">{JSON.stringify(a.result)}</span>}
          </span>
          <StatusBadge status={a.status === "ok" ? "success" : a.status === "error" ? "failed" : a.status} label={a.status === "ok" ? "Executed" : undefined} />
        </li>
      ))}
    </ul>
  );
}

export function RunDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const run = useQuery({
    queryKey: ["run", id],
    queryFn: () => api<RunDetail>(`/runs/${id}`),
    refetchInterval: (q) => (["queued", "running"].includes(q.state.data?.status ?? "") ? 3000 : false),
  });
  const cancel = useAction(() => api(`/runs/${id}/cancel`, { method: "POST" }), { success: "Run cancelled", invalidate: [["run", id]] });
  const retry = useAction(() => api<{ id: string }>(`/runs/${id}/retry`, { method: "POST" }), { success: "Retry started", onSuccess: (r) => navigate(`/runs/${r.id}`) });

  if (run.isError) return <Card><ErrorState error={run.error} onRetry={() => run.refetch()} /></Card>;
  if (!run.data) return <Card><LoadingBlock /></Card>;
  const r = run.data;
  const out = r.output ?? {};
  const duration = r.finished_at && r.started_at ? (new Date(r.finished_at).getTime() - new Date(r.started_at).getTime()) / 1000 : null;

  return (
    <>
      <PageHeader
        breadcrumb={
          <>
            <Link to="/runs" className="hover:text-fg">Agent runs</Link> / <Link to={`/agents/${r.agent_id}`} className="hover:text-fg">{r.agent_name}</Link>
          </>
        }
        title={
          <span className="flex items-center gap-3">
            Run <span className="font-mono text-base text-muted">{r.id.slice(0, 8)}</span> <StatusBadge status={r.status} />
          </span>
        }
        description={runSummary(r)}
        actions={
          <RequireRole role="operator">
            {!["completed", "failed", "cancelled"].includes(r.status) && (
              <Button variant="danger-ghost" onClick={() => cancel.mutate()} loading={cancel.isPending}>
                <Ban className="h-4 w-4" /> Cancel
              </Button>
            )}
            {["failed", "cancelled"].includes(r.status) && (
              <Button onClick={() => retry.mutate()} loading={retry.isPending}>
                <RotateCcw className="h-4 w-4" /> Retry
              </Button>
            )}
          </RequireRole>
        }
      />
      {r.status === "awaiting_approval" && (
        <div className="mb-4">
          <Callout tone="warn" title="Paused at an approval checkpoint" action={r.approvals[0] && <Link to={`/approvals/${r.approvals[0].id}`}><Button size="sm">Review approval</Button></Link>}>
            The run state is saved. It resumes exactly where it stopped once the request is approved or rejected.
          </Callout>
        </div>
      )}
      {r.error && (
        <div className="mb-4">
          <Callout tone="bad" title="Run failed">{r.error}</Callout>
        </div>
      )}
      <div className="grid gap-4 xl:grid-cols-3">
        <div className="space-y-4 xl:col-span-2">
          {(out.answer || out.actions_summary || out.narrative || out.analysis || out.structured) && (
            <Card>
              <CardHeader title="Result" />
              <CardBody className="space-y-3 text-sm">
                {out.analysis && (
                  <KeyValue
                    items={[
                      ["Category", titleCase(out.analysis.category)],
                      ["Priority", titleCase(out.analysis.priority)],
                      ["Summary", out.analysis.summary],
                    ]}
                  />
                )}
                {(out.answer || out.actions_summary) && <p className="whitespace-pre-wrap leading-relaxed text-fg">{out.answer ?? out.actions_summary}</p>}
                {out.narrative && <p className="leading-relaxed">{out.narrative.executive_summary}</p>}
                {out.structured && <Code>{JSON.stringify(out.structured, null, 2)}</Code>}
                {out.step_limit_reached && <Callout tone="warn" title="Step limit reached">The agent was stopped at its configured maximum number of steps.</Callout>}
              </CardBody>
            </Card>
          )}
          <Card>
            <CardHeader title="Execution trace" description={`${r.steps.length} steps · click a step to inspect inputs and outputs`} />
            <CardBody>
              {!r.steps.length ? <p className="text-[13px] text-muted">{r.status === "queued" ? "Waiting for a worker…" : "No steps recorded."}</p> : (
                <ol className="space-y-1.5">
                  {r.steps.map((s) => <StepRow key={s.id} step={s} />)}
                </ol>
              )}
            </CardBody>
          </Card>
        </div>
        <div className="space-y-4">
          <Card>
            <CardHeader title="Details" />
            <CardBody>
              <KeyValue
                items={[
                  ["Agent", <Link to={`/agents/${r.agent_id}`} className="text-accent hover:underline">{r.agent_name}</Link>],
                  ["Trigger", titleCase(r.trigger)],
                  ["Model", r.model ?? "—"],
                  ["Started", fmtDate(r.started_at)],
                  ["Duration", fmtDuration(duration)],
                  ["LLM calls", r.llm_calls],
                  ["Tokens", `${fmtNumber(r.input_tokens)} in · ${fmtNumber(r.output_tokens)} out`],
                  ["Attempts", r.attempts],
                  ...(r.parent_run_id ? [["Parent run", <Link to={`/runs/${r.parent_run_id}`} className="text-accent hover:underline">{r.parent_run_id.slice(0, 8)}</Link>] as [string, React.ReactNode]] : []),
                  ...(r.input?.email_id ? [["Email", <Link to={`/inbox/${r.input.email_id}`} className="text-accent hover:underline">Open email</Link>] as [string, React.ReactNode]] : []),
                  ...(r.input?.document_id ? [["Document", <Link to={`/documents/${r.input.document_id}`} className="text-accent hover:underline">Open document</Link>] as [string, React.ReactNode]] : []),
                ]}
              />
            </CardBody>
          </Card>
          <Card>
            <CardHeader title="Verified actions" description="What the agent actually executed (from the tool log, not the model's claims)." />
            <CardBody>
              <VerifiedActions actions={out.verified_actions ?? []} />
            </CardBody>
          </Card>
          {!!r.approvals.length && (
            <Card>
              <CardHeader title="Approvals" />
              <CardBody className="space-y-2">
                {r.approvals.map((a) => (
                  <Link key={a.id} to={`/approvals/${a.id}`} className="flex items-center justify-between gap-2 rounded-lg border border-border px-3 py-2 hover:bg-surface-2">
                    <span className="truncate text-[13px]">{a.title}</span>
                    <StatusBadge status={a.status} />
                  </Link>
                ))}
              </CardBody>
            </Card>
          )}
          {!!r.children.length && (
            <Card>
              <CardHeader title="Delegated runs" />
              <CardBody className="space-y-2">
                {r.children.map((c) => (
                  <Link key={c.id} to={`/runs/${c.id}`} className="flex items-center justify-between gap-2 rounded-lg border border-border px-3 py-2 hover:bg-surface-2">
                    <span className="text-[13px]">{c.agent_name}</span>
                    <StatusBadge status={c.status} />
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
