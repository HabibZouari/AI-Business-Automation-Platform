import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Download, RotateCcw, XCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { RequireRole } from "@/components/layout/AppShell";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Textarea } from "@/components/ui/form";
import { Callout, ErrorState, KeyValue, LoadingBlock, PageHeader } from "@/components/ui/misc";
import { api, download } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useAction } from "@/lib/hooks";
import type { DocumentItem } from "@/lib/types";
import { fmtDate, fmtDuration, titleCase } from "@/lib/utils";

function FieldsEditor({ data, onChange, readOnly }: { data: Record<string, any>; onChange: (d: Record<string, any>) => void; readOnly: boolean }) {
  const scalar = Object.entries(data).filter(([, v]) => !Array.isArray(v) && (v === null || typeof v !== "object"));
  const complex = Object.entries(data).filter(([, v]) => Array.isArray(v) || (v !== null && typeof v === "object"));
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2">
        {scalar.map(([k, v]) => (
          <Field key={k} label={titleCase(k)}>
            <Input
              value={v ?? ""}
              readOnly={readOnly}
              placeholder="Not found in document"
              onChange={(e) => {
                const raw = e.target.value;
                const asNumber = typeof v === "number" || ["total", "subtotal", "tax", "contract_value"].includes(k);
                onChange({ ...data, [k]: raw === "" ? null : asNumber && !Number.isNaN(Number(raw)) ? Number(raw) : raw });
              }}
            />
          </Field>
        ))}
      </div>
      {complex.map(([k, v]) => (
        <ComplexField key={k} name={k} value={v} readOnly={readOnly} onChange={(nv) => onChange({ ...data, [k]: nv })} />
      ))}
    </div>
  );
}

function ComplexField({ name, value, onChange, readOnly }: { name: string; value: unknown; onChange: (v: unknown) => void; readOnly: boolean }) {
  const [text, setText] = useState(JSON.stringify(value, null, 2));
  const [error, setError] = useState<string>();
  useEffect(() => setText(JSON.stringify(value, null, 2)), [value]);
  if (name === "line_items" && Array.isArray(value) && readOnly) {
    return (
      <div>
        <div className="mb-1.5 text-[13px] font-medium">Line items</div>
        <table className="w-full text-[13px]">
          <thead className="text-xs text-muted">
            <tr>
              <th className="py-1 text-left font-medium">Description</th>
              <th className="py-1 text-right font-medium">Qty</th>
              <th className="py-1 text-right font-medium">Unit price</th>
              <th className="py-1 text-right font-medium">Amount</th>
            </tr>
          </thead>
          <tbody className="tabular">
            {value.map((li: any, i: number) => (
              <tr key={i} className="border-t border-border">
                <td className="py-1.5">{li.description}</td>
                <td className="py-1.5 text-right">{li.quantity ?? "—"}</td>
                <td className="py-1.5 text-right">{li.unit_price ?? "—"}</td>
                <td className="py-1.5 text-right">{li.amount ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }
  return (
    <Field label={titleCase(name)} error={error} hint="JSON">
      <Textarea
        value={text}
        readOnly={readOnly}
        rows={Math.min(12, text.split("\n").length + 1)}
        className="font-mono text-xs"
        onChange={(e) => {
          setText(e.target.value);
          try {
            onChange(JSON.parse(e.target.value));
            setError(undefined);
          } catch {
            setError("Invalid JSON");
          }
        }}
      />
    </Field>
  );
}

export function DocumentDetailPage() {
  const { id } = useParams();
  const { can } = useAuth();
  const doc = useQuery({
    queryKey: ["document", id],
    queryFn: () => api<DocumentItem>(`/documents/${id}`),
    refetchInterval: (q) => (["uploaded", "processing"].includes(q.state.data?.status ?? "") ? 2500 : false),
  });
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Record<string, any>>({});
  const [decision, setDecision] = useState<null | boolean>(null);
  const [note, setNote] = useState("");
  useEffect(() => {
    if (doc.data?.extracted_data) setDraft(doc.data.extracted_data);
  }, [doc.data?.extracted_data]);

  const save = useAction(() => api(`/documents/${id}/extraction`, { method: "PATCH", body: { extracted_data: draft } }), { success: "Corrections saved and re-validated", invalidate: [["document", id], ["documents"]], onSuccess: () => setEditing(false) });
  const review = useAction(() => api(`/documents/${id}/review`, { method: "POST", body: { approved: decision, note } }), { success: decision ? "Document approved" : "Document rejected", invalidate: [["document", id], ["documents"], ["approvals"]], onSuccess: () => setDecision(null) });
  const reprocess = useAction(() => api(`/documents/${id}/reprocess`, { method: "POST" }), { success: "Reprocessing", invalidate: [["document", id]] });

  if (doc.isError) return <Card><ErrorState error={doc.error} /></Card>;
  if (!doc.data) return <Card><LoadingBlock /></Card>;
  const d = doc.data;
  const processing = ["uploaded", "processing"].includes(d.status);
  const decided = ["approved", "rejected"].includes(d.status);
  const pendingApproval = d.approvals?.find((a) => a.status === "pending");

  return (
    <>
      <PageHeader
        breadcrumb={<Link to="/documents" className="hover:text-fg">Documents</Link>}
        title={
          <span className="flex items-center gap-3">
            {d.filename} <StatusBadge status={d.status} />
          </span>
        }
        description={d.doc_type ? `${titleCase(d.doc_type)}${d.classification_confidence != null ? ` · ${Math.round(d.classification_confidence * 100)}% classification confidence` : ""}` : processing ? "Processing in a background worker…" : undefined}
        actions={
          <>
            <Button onClick={() => download(`/documents/${id}/file`, undefined, d.filename)}>
              <Download className="h-4 w-4" /> Original
            </Button>
            <RequireRole role="operator">
              {!processing && !decided && (
                <Button onClick={() => reprocess.mutate()} loading={reprocess.isPending}>
                  <RotateCcw className="h-4 w-4" /> Reprocess
                </Button>
              )}
              {!processing && !decided && d.status !== "failed" && (
                <>
                  <Button variant="danger-ghost" onClick={() => setDecision(false)}>
                    <XCircle className="h-4 w-4" /> Reject
                  </Button>
                  <Button variant="primary" onClick={() => setDecision(true)}>
                    <CheckCircle2 className="h-4 w-4" /> Approve
                  </Button>
                </>
              )}
            </RequireRole>
          </>
        }
      />
      {d.processing_error && (
        <div className="mb-4">
          <Callout tone="bad" title="Processing failed">{d.processing_error}</Callout>
        </div>
      )}
      {pendingApproval && (
        <div className="mb-4">
          <Callout tone="warn" title="Approval requested" action={<Link to={`/approvals/${pendingApproval.id}`}><Button size="sm">Open request</Button></Link>}>
            This document matched an approval rule and was routed for a decision.
          </Callout>
        </div>
      )}
      <div className="grid gap-4 xl:grid-cols-3">
        <div className="space-y-4 xl:col-span-2">
          <Card>
            <CardHeader
              title="Extracted data"
              description="Structured fields extracted by the Document Agent. Correct anything wrong — validation re-runs on save."
              actions={
                !processing && !decided && can("operator") && Object.keys(d.extracted_data ?? {}).length > 0 && (editing ? (
                  <>
                    <Button size="sm" onClick={() => (setDraft(d.extracted_data ?? {}), setEditing(false))}>Cancel</Button>
                    <Button size="sm" variant="primary" loading={save.isPending} onClick={() => save.mutate()}>Save & re-validate</Button>
                  </>
                ) : (
                  <Button size="sm" onClick={() => setEditing(true)}>Edit fields</Button>
                ))
              }
            />
            <CardBody>
              {processing ? <LoadingBlock rows={3} /> : Object.keys(d.extracted_data ?? {}).length ? <FieldsEditor data={editing ? draft : d.extracted_data!} onChange={setDraft} readOnly={!editing} /> : <p className="text-[13px] text-muted">No structured data extracted.</p>}
            </CardBody>
          </Card>
          <Card>
            <CardHeader title="Extracted text" description={d.ocr_used ? "Includes text recognised with OCR" : "Embedded document text"} />
            <CardBody>
              <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-lg bg-surface-2 p-3 text-xs leading-relaxed">{d.text_excerpt || "—"}</pre>
            </CardBody>
          </Card>
        </div>
        <div className="space-y-4">
          <Card>
            <CardHeader title="Validation" description="Deterministic checks on the extracted data" />
            <CardBody className="space-y-2">
              {processing ? (
                <p className="text-[13px] text-muted">Pending…</p>
              ) : !d.validation_issues?.length ? (
                <p className="flex items-center gap-2 text-[13px] text-good">
                  <CheckCircle2 className="h-4 w-4" /> All checks passed
                </p>
              ) : (
                d.validation_issues.map((i, n) => (
                  <div key={n} className="flex gap-2 rounded-lg border border-border px-3 py-2 text-[13px]">
                    {i.severity === "error" ? <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-bad" /> : <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warn" />}
                    <span>
                      <span className="font-medium">{titleCase(i.field)}</span> <Badge tone={i.severity === "error" ? "bad" : "warn"}>{i.severity}</Badge>
                      <span className="block text-muted">{i.message}</span>
                    </span>
                  </div>
                ))
              )}
            </CardBody>
          </Card>
          <Card>
            <CardHeader title="Processing" />
            <CardBody>
              <KeyValue
                items={[
                  ["Uploaded", fmtDate(d.created_at)],
                  ["Processed", fmtDate(d.processed_at)],
                  ["Duration", fmtDuration(d.processing_ms != null ? d.processing_ms / 1000 : null)],
                  ["Pages", d.page_count ?? "—"],
                  ["OCR", d.ocr_used ? "Yes" : "No"],
                  ["Agent run", d.agent_run_id ? <Link to={`/runs/${d.agent_run_id}`} className="text-accent hover:underline">{d.run?.status ?? "Open"}</Link> : "—"],
                  ["Review note", d.review_note ?? "—"],
                ]}
              />
            </CardBody>
          </Card>
          {!!d.approvals?.length && (
            <Card>
              <CardHeader title="Approval history" />
              <CardBody className="space-y-2">
                {d.approvals.map((a) => (
                  <Link key={a.id} to={`/approvals/${a.id}`} className="flex items-center justify-between rounded-lg border border-border px-3 py-2 hover:bg-surface-2">
                    <span className="text-[13px]">{fmtDate(a.created_at)}</span>
                    <StatusBadge status={a.status} />
                  </Link>
                ))}
              </CardBody>
            </Card>
          )}
        </div>
      </div>
      <Dialog
        open={decision !== null}
        onOpenChange={(o) => !o && setDecision(null)}
        title={decision ? "Approve document" : "Reject document"}
        description={pendingApproval ? "This records your decision on the pending approval request." : undefined}
        footer={
          <>
            <Button onClick={() => setDecision(null)}>Cancel</Button>
            <Button variant={decision ? "primary" : "danger"} loading={review.isPending} onClick={() => review.mutate()}>
              {decision ? "Approve" : "Reject"}
            </Button>
          </>
        }
      >
        <Field label="Note (optional)">
          <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} />
        </Field>
      </Dialog>
    </>
  );
}
