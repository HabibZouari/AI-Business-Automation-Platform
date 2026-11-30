import { useNavigate } from "react-router-dom";
import { StatusBadge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/misc";
import { Table, Td, Th, Tr } from "@/components/ui/table";
import type { Run } from "@/lib/types";
import { fmtDuration, fmtNumber, fmtRelative, titleCase } from "@/lib/utils";

export function runSummary(r: Run): string {
  const i = r.input ?? {};
  if (typeof i.task === "string") return i.task;
  if (i.email_id) return "Analyse incoming email";
  if (i.document_id) return "Process document";
  if (i.report_id) return "Generate business report";
  return "—";
}

export function RunsTable({ runs, showAgent = true }: { runs: Run[]; showAgent?: boolean }) {
  const navigate = useNavigate();
  if (!runs.length) return <EmptyState title="No runs yet" description="Runs appear when agents are triggered by n8n, schedules, documents or manually." />;
  return (
    <Table>
      <thead>
        <tr>
          <Th>Status</Th>
          {showAgent && <Th>Agent</Th>}
          <Th>Task</Th>
          <Th>Trigger</Th>
          <Th className="text-right">Steps</Th>
          <Th className="text-right">Tokens</Th>
          <Th className="text-right">Duration</Th>
          <Th className="text-right">Started</Th>
        </tr>
      </thead>
      <tbody>
        {runs.map((r) => {
          const duration = r.finished_at && r.started_at ? (new Date(r.finished_at).getTime() - new Date(r.started_at).getTime()) / 1000 : null;
          return (
            <Tr key={r.id} onClick={() => navigate(`/runs/${r.id}`)}>
              <Td>
                <StatusBadge status={r.status} />
              </Td>
              {showAgent && <Td className="font-medium whitespace-nowrap">{r.agent_name}</Td>}
              <Td className="max-w-md truncate text-muted">{runSummary(r)}</Td>
              <Td>{titleCase(r.trigger)}</Td>
              <Td className="text-right tabular">{r.steps_count}</Td>
              <Td className="text-right tabular">{fmtNumber(r.input_tokens + r.output_tokens)}</Td>
              <Td className="text-right tabular">{fmtDuration(duration)}</Td>
              <Td className="text-right whitespace-nowrap text-muted">{fmtRelative(r.created_at)}</Td>
            </Tr>
          );
        })}
      </tbody>
    </Table>
  );
}
