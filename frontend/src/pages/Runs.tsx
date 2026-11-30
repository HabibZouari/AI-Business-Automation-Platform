import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Card } from "@/components/ui/card";
import { Select } from "@/components/ui/form";
import { ErrorState, LoadingBlock, PageHeader } from "@/components/ui/misc";
import { FilterBar, Pagination } from "@/components/ui/table";
import { api } from "@/lib/api";
import type { Agent, Page, Run } from "@/lib/types";
import { RunsTable } from "./runsTable";

export function RunsPage() {
  const [status, setStatus] = useState("");
  const [agentId, setAgentId] = useState("");
  const [trigger, setTrigger] = useState("");
  const [offset, setOffset] = useState(0);
  const agents = useQuery({ queryKey: ["agents"], queryFn: () => api<Agent[]>("/agents") });
  const runs = useQuery({
    queryKey: ["runs", { status, agentId, trigger, offset }],
    queryFn: () => api<Page<Run>>("/runs", { query: { status, agent_id: agentId, trigger, limit: 25, offset } }),
    refetchInterval: 20000,
  });
  return (
    <>
      <PageHeader title="Agent runs" description="Execution history of every agent, with each reasoning step, tool call and approval." />
      <Card>
        <FilterBar>
          <Select value={agentId} onChange={(e) => (setAgentId(e.target.value), setOffset(0))} className="w-56" aria-label="Agent">
            <option value="">All agents</option>
            {agents.data?.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </Select>
          <Select value={status} onChange={(e) => (setStatus(e.target.value), setOffset(0))} className="w-48" aria-label="Status">
            <option value="">All statuses</option>
            {["queued", "running", "awaiting_approval", "completed", "failed", "cancelled"].map((s) => (
              <option key={s} value={s}>
                {s.replace("_", " ")}
              </option>
            ))}
          </Select>
          <Select value={trigger} onChange={(e) => (setTrigger(e.target.value), setOffset(0))} className="w-40" aria-label="Trigger">
            <option value="">All triggers</option>
            {["manual", "n8n", "schedule", "event", "orchestrator"].map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </Select>
        </FilterBar>
        {runs.isLoading ? <LoadingBlock /> : runs.isError ? <ErrorState error={runs.error} onRetry={() => runs.refetch()} /> : <RunsTable runs={runs.data!.items} />}
        {runs.data && <Pagination total={runs.data.total} limit={25} offset={offset} onChange={setOffset} />}
      </Card>
    </>
  );
}
