import { useQuery } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Badge, RiskBadge, StatusBadge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { EmptyState, ErrorState, LoadingBlock, PageHeader, Tabs, TabsList, TabsTrigger } from "@/components/ui/misc";
import { Pagination, Table, Td, Th, Tr } from "@/components/ui/table";
import { api } from "@/lib/api";
import type { Approval, Page } from "@/lib/types";
import { fmtRelative, titleCase } from "@/lib/utils";

export function ApprovalsPage() {
  const navigate = useNavigate();
  const [tab, setTab] = useState("pending");
  const [offset, setOffset] = useState(0);
  const approvals = useQuery({
    queryKey: ["approvals", tab, offset],
    queryFn: () => api<Page<Approval>>("/approvals", { query: { status: tab === "pending" ? "pending" : undefined, limit: 25, offset } }),
    refetchInterval: 20000,
  });
  const counts = approvals.data?.counts ?? {};
  return (
    <>
      <PageHeader title="Approvals" description="Sensitive actions proposed by agents or workflows wait here until a person with the required role approves or rejects them. Nothing is executed before that." />
      <Tabs value={tab} onValueChange={(v) => (setTab(v), setOffset(0))}>
        <TabsList>
          <TabsTrigger value="pending">Pending {counts.pending ? `(${counts.pending})` : ""}</TabsTrigger>
          <TabsTrigger value="all">History</TabsTrigger>
        </TabsList>
      </Tabs>
      <Card>
        {approvals.isLoading ? (
          <LoadingBlock />
        ) : approvals.isError ? (
          <ErrorState error={approvals.error} />
        ) : !approvals.data?.items.length ? (
          <EmptyState icon={<ShieldCheck className="h-5 w-5" />} title={tab === "pending" ? "Nothing waiting for approval" : "No approval history yet"} description="Approval rules decide which actions need a human decision (Settings → Approval rules)." />
        ) : (
          <Table>
            <thead>
              <tr>
                <Th>Request</Th>
                <Th>Action</Th>
                <Th>Risk</Th>
                <Th>Requested by</Th>
                <Th>Status</Th>
                <Th className="text-right">{tab === "pending" ? "Requested" : "Decided"}</Th>
              </tr>
            </thead>
            <tbody>
              {approvals.data.items.map((a) => (
                <Tr key={a.id} onClick={() => navigate(`/approvals/${a.id}`)}>
                  <Td className="max-w-lg">
                    <div className="truncate font-medium">{a.title}</div>
                    <div className="truncate text-xs text-muted">{a.summary.split("\n")[0]}</div>
                  </Td>
                  <Td>
                    <Badge>{titleCase(a.action_type)}</Badge>
                  </Td>
                  <Td>
                    <RiskBadge risk={a.risk_level} />
                  </Td>
                  <Td className="text-muted">{a.requested_by}</Td>
                  <Td>
                    <StatusBadge status={a.status} />
                  </Td>
                  <Td className="text-right whitespace-nowrap text-muted">{fmtRelative(tab === "pending" ? a.created_at : a.decided_at ?? a.created_at)}</Td>
                </Tr>
              ))}
            </tbody>
          </Table>
        )}
        {approvals.data && <Pagination total={approvals.data.total} limit={25} offset={offset} onChange={setOffset} />}
      </Card>
    </>
  );
}
