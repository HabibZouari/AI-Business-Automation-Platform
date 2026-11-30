import { useQuery } from "@tanstack/react-query";
import { FileText, ScanText, UploadCloud } from "lucide-react";
import { useRef, useState, type DragEvent } from "react";
import { useNavigate } from "react-router-dom";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { Input, Select } from "@/components/ui/form";
import { EmptyState, ErrorState, LoadingBlock, PageHeader } from "@/components/ui/misc";
import { FilterBar, Pagination, Table, Td, Th, Tr } from "@/components/ui/table";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useAction } from "@/lib/hooks";
import type { DocumentItem, Page } from "@/lib/types";
import { cn, fmtMoney, fmtRelative, titleCase } from "@/lib/utils";

export function DocumentsPage() {
  const navigate = useNavigate();
  const { can } = useAuth();
  const [status, setStatus] = useState("");
  const [docType, setDocType] = useState("");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [dragging, setDragging] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const docs = useQuery({
    queryKey: ["documents", { status, docType, q, offset }],
    queryFn: () => api<Page<DocumentItem>>("/documents", { query: { status, doc_type: docType, q, limit: 25, offset } }),
    refetchInterval: (query) => (query.state.data?.items.some((d) => ["uploaded", "processing"].includes(d.status)) ? 3000 : 30000),
  });
  const upload = useAction(
    async (files: File[]) => {
      for (const f of files) {
        const form = new FormData();
        form.append("file", f);
        await api("/documents", { method: "POST", form });
      }
      return files.length;
    },
    { success: (n) => `${n} document(s) uploaded — processing in the background`, invalidate: [["documents"]] },
  );
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    if (e.dataTransfer.files.length) upload.mutate(Array.from(e.dataTransfer.files));
  };
  const counts = docs.data?.counts ?? {};

  return (
    <>
      <PageHeader title="Document Intelligence" description="Upload invoices, contracts, receipts and other PDFs/DOCX. Text is extracted (with OCR for scans), classified, structured and validated by the Document Agent in background workers." />
      {can("operator") && (
        <div
          onDragOver={(e) => (e.preventDefault(), setDragging(true))}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          onClick={() => fileRef.current?.click()}
          className={cn("mb-5 flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-8 text-center transition-colors", dragging ? "border-accent bg-accent-soft" : "border-border bg-surface hover:border-border-strong")}
        >
          <input ref={fileRef} type="file" multiple className="hidden" accept=".pdf,.docx,.png,.jpg,.jpeg,.tif,.tiff" onChange={(e) => e.target.files?.length && upload.mutate(Array.from(e.target.files))} />
          <UploadCloud className="mb-2 h-6 w-6 text-muted" />
          <p className="text-sm font-medium">{upload.isPending ? "Uploading…" : "Drop files here or click to upload"}</p>
          <p className="mt-0.5 text-xs text-muted">PDF, DOCX, PNG, JPEG, TIFF · scanned documents are OCR'd automatically</p>
        </div>
      )}
      <Card>
        <FilterBar>
          <Input value={q} onChange={(e) => (setQ(e.target.value), setOffset(0))} placeholder="Full-text search…" className="w-72" />
          <Select value={status} onChange={(e) => (setStatus(e.target.value), setOffset(0))} className="w-44" aria-label="Status">
            <option value="">All statuses</option>
            {["processing", "needs_review", "validated", "approved", "rejected", "failed"].map((s) => (
              <option key={s} value={s}>
                {titleCase(s)} {counts[s] ? `(${counts[s]})` : ""}
              </option>
            ))}
          </Select>
          <Select value={docType} onChange={(e) => (setDocType(e.target.value), setOffset(0))} className="w-44" aria-label="Type">
            <option value="">All types</option>
            {["invoice", "contract", "receipt", "purchase_order", "other"].map((s) => (
              <option key={s} value={s}>
                {titleCase(s)}
              </option>
            ))}
          </Select>
        </FilterBar>
        {docs.isLoading ? (
          <LoadingBlock />
        ) : docs.isError ? (
          <ErrorState error={docs.error} />
        ) : !docs.data?.items.length ? (
          <EmptyState icon={<FileText className="h-5 w-5" />} title="No documents" description="Uploaded documents and their extracted data appear here." />
        ) : (
          <Table>
            <thead>
              <tr>
                <Th>Document</Th>
                <Th>Type</Th>
                <Th>Status</Th>
                <Th>Validation</Th>
                <Th className="text-right">Total</Th>
                <Th className="text-right">Uploaded</Th>
              </tr>
            </thead>
            <tbody>
              {docs.data.items.map((d) => (
                <Tr key={d.id} onClick={() => navigate(`/documents/${d.id}`)}>
                  <Td>
                    <div className="flex items-center gap-2 font-medium">
                      {d.filename}
                      {d.ocr_used && (
                        <Badge icon={<ScanText className="h-3 w-3" />} tone="neutral">
                          OCR
                        </Badge>
                      )}
                    </div>
                    {d.processing_error && <div className="max-w-md truncate text-xs text-bad">{d.processing_error}</div>}
                  </Td>
                  <Td>{d.doc_type ? <Badge>{titleCase(d.doc_type)}</Badge> : "—"}</Td>
                  <Td>
                    <StatusBadge status={d.status} />
                  </Td>
                  <Td>{d.processed_at ? d.issue_count ? <span className={d.has_errors ? "text-bad" : "text-warn"}>{d.issue_count} issue(s)</span> : <span className="text-good">Passed</span> : "—"}</Td>
                  <Td className="text-right tabular">{d.total !== null ? fmtMoney(d.total, d.currency) : "—"}</Td>
                  <Td className="text-right whitespace-nowrap text-muted">{fmtRelative(d.created_at)}</Td>
                </Tr>
              ))}
            </tbody>
          </Table>
        )}
        {docs.data && <Pagination total={docs.data.total} limit={25} offset={offset} onChange={setOffset} />}
      </Card>
    </>
  );
}
