import { useQuery } from "@tanstack/react-query";
import { FileUp, Library, Plus, RefreshCw, Search, Trash2 } from "lucide-react";
import { useRef, useState } from "react";
import { RequireRole } from "@/components/layout/AppShell";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Select, Textarea } from "@/components/ui/form";
import { EmptyState, ErrorState, LoadingBlock, PageHeader } from "@/components/ui/misc";
import { Table, Td, Th, Tr } from "@/components/ui/table";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import type { Agent } from "@/lib/types";
import { cn, fmtNumber, fmtRelative } from "@/lib/utils";

type Collection = { id: string; name: string; description: string; source_count: number; chunk_count: number; agents: { id: string; name: string }[] };
type Source = { id: string; title: string; source_type: string; filename: string | null; status: string; error: string | null; chunk_count: number; embedded_count: number; char_count: number; created_at: string };
type Hit = { chunk_id: string; source_title: string; collection: string; content: string; score: number; keyword_rank: number | null; semantic_distance: number | null; citation: string };

export function KnowledgePage() {
  const collections = useQuery({ queryKey: ["knowledge", "collections"], queryFn: () => api<Collection[]>("/knowledge/collections") });
  const [selected, setSelected] = useState<string | null>(null);
  const current = collections.data?.find((c) => c.id === selected) ?? collections.data?.[0];
  const [newOpen, setNewOpen] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const create = useAction(() => api<{ id: string }>("/knowledge/collections", { method: "POST", body: { name, description } }), {
    success: "Collection created",
    invalidate: [["knowledge"]],
    onSuccess: (c) => (setSelected(c.id), setNewOpen(false), setName(""), setDescription("")),
  });

  return (
    <>
      <PageHeader
        title="Knowledge Base"
        description="Business documents that agents retrieve with semantic + keyword search (pgvector). Agents only see the collections assigned to them."
        actions={
          <RequireRole role="manager">
            <Button variant="primary" onClick={() => setNewOpen(true)}>
              <Plus className="h-4 w-4" /> New collection
            </Button>
          </RequireRole>
        }
      />
      {collections.isError && <Card><ErrorState error={collections.error} /></Card>}
      {collections.data && !collections.data.length ? (
        <Card>
          <EmptyState icon={<Library className="h-5 w-5" />} title="No knowledge collections" description="Create a collection (e.g. Support policies, Product catalog) and add documents to it." action={<Button onClick={() => setNewOpen(true)}>New collection</Button>} />
        </Card>
      ) : (
        <div className="grid gap-4 lg:grid-cols-[280px_1fr]">
          <Card className="h-fit p-2">
            {collections.isLoading && <LoadingBlock rows={3} />}
            {collections.data?.map((c) => (
              <button key={c.id} onClick={() => setSelected(c.id)} className={cn("w-full rounded-lg px-3 py-2.5 text-left transition-colors", current?.id === c.id ? "bg-surface-2" : "hover:bg-surface-2/60")}>
                <div className="text-[13.5px] font-medium text-fg">{c.name}</div>
                <div className="text-xs text-muted">
                  {c.source_count} sources · {fmtNumber(c.chunk_count)} chunks
                </div>
              </button>
            ))}
          </Card>
          {current && <CollectionPanel collection={current} />}
        </div>
      )}
      <SearchTester />
      <Dialog
        open={newOpen}
        onOpenChange={setNewOpen}
        title="New knowledge collection"
        footer={
          <>
            <Button onClick={() => setNewOpen(false)}>Cancel</Button>
            <Button variant="primary" disabled={name.length < 2} loading={create.isPending} onClick={() => create.mutate()}>
              Create
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <Field label="Name">
            <Input value={name} onChange={(e) => setName(e.target.value)} autoFocus />
          </Field>
          <Field label="Description">
            <Input value={description} onChange={(e) => setDescription(e.target.value)} />
          </Field>
        </div>
      </Dialog>
    </>
  );
}

function CollectionPanel({ collection }: { collection: Collection }) {
  const sources = useQuery({
    queryKey: ["knowledge", "sources", collection.id],
    queryFn: () => api<Source[]>(`/knowledge/collections/${collection.id}/sources`),
    refetchInterval: (q) => (q.state.data?.some((s) => ["pending", "processing"].includes(s.status)) ? 3000 : false),
  });
  const fileRef = useRef<HTMLInputElement>(null);
  const [textOpen, setTextOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const upload = useAction(
    (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return api(`/knowledge/collections/${collection.id}/sources`, { method: "POST", form });
    },
    { success: "Uploaded — indexing in the background", invalidate: [["knowledge"]] },
  );
  const addText = useAction(() => api(`/knowledge/collections/${collection.id}/text`, { method: "POST", body: { title, content } }), {
    success: "Added — indexing in the background",
    invalidate: [["knowledge"]],
    onSuccess: () => (setTextOpen(false), setTitle(""), setContent("")),
  });
  const remove = useAction((id: string) => api(`/knowledge/sources/${id}`, { method: "DELETE" }), { success: "Source removed", invalidate: [["knowledge"]] });
  const reindex = useAction((id: string) => api(`/knowledge/sources/${id}/reindex`, { method: "POST" }), { success: "Re-indexing", invalidate: [["knowledge"]] });
  const removeCollection = useAction(() => api(`/knowledge/collections/${collection.id}`, { method: "DELETE" }), { success: "Collection deleted", invalidate: [["knowledge"]] });

  return (
    <Card>
      <CardHeader
        title={collection.name}
        description={
          <>
            {collection.description || "No description"} · Used by: {collection.agents.length ? collection.agents.map((a) => a.name).join(", ") : <span className="text-warn">no agents yet (assign in agent settings)</span>}
          </>
        }
        actions={
          <RequireRole role="operator">
            <input ref={fileRef} type="file" className="hidden" accept=".pdf,.docx,.txt,.md,.csv,.png,.jpg,.jpeg" onChange={(e) => e.target.files?.[0] && upload.mutate(e.target.files[0])} />
            <Button size="sm" onClick={() => setTextOpen(true)}>
              <Plus className="h-3.5 w-3.5" /> Add text
            </Button>
            <Button size="sm" variant="primary" loading={upload.isPending} onClick={() => fileRef.current?.click()}>
              <FileUp className="h-3.5 w-3.5" /> Upload file
            </Button>
          </RequireRole>
        }
      />
      {sources.isLoading ? (
        <LoadingBlock rows={3} />
      ) : !sources.data?.length ? (
        <EmptyState title="No sources yet" description="Upload PDF, DOCX, TXT or Markdown files, or paste text." />
      ) : (
        <Table>
          <thead>
            <tr>
              <Th>Source</Th>
              <Th>Status</Th>
              <Th className="text-right">Chunks</Th>
              <Th className="text-right">Embedded</Th>
              <Th className="text-right">Added</Th>
              <Th />
            </tr>
          </thead>
          <tbody>
            {sources.data.map((s) => (
              <Tr key={s.id}>
                <Td>
                  <div className="font-medium">{s.title}</div>
                  <div className="text-xs text-muted">
                    {s.source_type} · {fmtNumber(s.char_count)} chars{s.error && <span className="text-warn"> · {s.error}</span>}
                  </div>
                </Td>
                <Td>
                  <StatusBadge status={s.status} />
                </Td>
                <Td className="text-right tabular">{s.chunk_count}</Td>
                <Td className="text-right tabular">{s.embedded_count}</Td>
                <Td className="text-right text-muted">{fmtRelative(s.created_at)}</Td>
                <Td className="text-right whitespace-nowrap">
                  <RequireRole role="operator">
                    <Button size="icon" variant="ghost" aria-label="Re-index" onClick={() => reindex.mutate(s.id)}>
                      <RefreshCw className="h-3.5 w-3.5" />
                    </Button>
                  </RequireRole>
                  <RequireRole role="manager">
                    <Button size="icon" variant="ghost" aria-label="Delete" onClick={() => confirm(`Remove "${s.title}"?`) && remove.mutate(s.id)}>
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </RequireRole>
                </Td>
              </Tr>
            ))}
          </tbody>
        </Table>
      )}
      <RequireRole role="manager">
        <div className="flex justify-end border-t border-border px-5 py-2">
          <Button size="sm" variant="danger-ghost" onClick={() => confirm(`Delete collection "${collection.name}" and all its sources?`) && removeCollection.mutate()}>
            Delete collection
          </Button>
        </div>
      </RequireRole>
      <Dialog
        open={textOpen}
        onOpenChange={setTextOpen}
        title="Add text source"
        size="lg"
        footer={
          <>
            <Button onClick={() => setTextOpen(false)}>Cancel</Button>
            <Button variant="primary" disabled={title.length < 2 || content.length < 10} loading={addText.isPending} onClick={() => addText.mutate()}>
              Add
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <Field label="Title">
            <Input value={title} onChange={(e) => setTitle(e.target.value)} />
          </Field>
          <Field label="Content">
            <Textarea value={content} onChange={(e) => setContent(e.target.value)} rows={12} />
          </Field>
        </div>
      </Dialog>
    </Card>
  );
}

function SearchTester() {
  const agents = useQuery({ queryKey: ["agents"], queryFn: () => api<Agent[]>("/agents") });
  const [query, setQuery] = useState("");
  const [agentId, setAgentId] = useState("");
  const search = useAction(() => api<{ results: Hit[]; semantic_enabled: boolean }>("/knowledge/search", { method: "POST", body: { query, agent_id: agentId || null, top_k: 6 } }));
  return (
    <Card className="mt-4">
      <CardHeader title="Retrieval tester" description="Run the same hybrid retrieval agents use. Choose an agent to search only what it is authorized to read." />
      <CardBody>
        <form
          className="flex flex-wrap gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (query.trim().length >= 2) search.mutate();
          }}
        >
          <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Ask something your documents should answer…" className="min-w-64 flex-1" />
          <Select value={agentId} onChange={(e) => setAgentId(e.target.value)} className="w-60" aria-label="As agent">
            <option value="">All collections</option>
            {agents.data?.map((a) => (
              <option key={a.id} value={a.id}>
                As {a.name}
              </option>
            ))}
          </Select>
          <Button type="submit" variant="primary" loading={search.isPending}>
            <Search className="h-4 w-4" /> Search
          </Button>
        </form>
        {search.data && (
          <div className="mt-4 space-y-3">
            <p className="text-xs text-muted">{search.data.semantic_enabled ? "Semantic (pgvector) + keyword retrieval, fused with reciprocal rank fusion." : "Keyword retrieval only — configure an embedding model in Integrations for semantic search."}</p>
            {!search.data.results.length && <p className="text-[13px] text-muted">No matching passages.</p>}
            {search.data.results.map((h) => (
              <div key={h.chunk_id} className="rounded-lg border border-border p-3">
                <div className="mb-1 flex flex-wrap items-center gap-2 text-xs">
                  <Badge tone="accent">{h.citation}</Badge>
                  <span className="text-muted">{h.collection}</span>
                  {h.semantic_distance !== null && <span className="text-subtle">similarity {(1 - h.semantic_distance).toFixed(2)}</span>}
                  {h.keyword_rank !== null && <span className="text-subtle">keyword #{h.keyword_rank}</span>}
                </div>
                <p className="line-clamp-4 whitespace-pre-wrap text-[13px] text-fg">{h.content}</p>
              </div>
            ))}
          </div>
        )}
      </CardBody>
    </Card>
  );
}
