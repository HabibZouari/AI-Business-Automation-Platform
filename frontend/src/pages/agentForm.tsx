import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Checkbox, Field, Input, Select, Textarea } from "@/components/ui/form";
import { api } from "@/lib/api";
import type { Agent, Template, Tool, Workflow } from "@/lib/types";
import { titleCase } from "@/lib/utils";

export type AgentFormValue = {
  slug: string;
  name: string;
  description: string;
  role: string;
  template: string;
  instructions: string;
  model: string;
  temperature: number;
  max_steps: number;
  tools: string[];
  allowed_workflows: string[];
  collection_ids: string[];
  enabled: boolean;
};

export function emptyAgent(): AgentFormValue {
  return { slug: "", name: "", description: "", role: "", template: "custom", instructions: "", model: "", temperature: 0.2, max_steps: 8, tools: [], allowed_workflows: [], collection_ids: [], enabled: true };
}

export function fromAgent(a: Agent): AgentFormValue {
  return {
    slug: a.slug,
    name: a.name,
    description: a.description,
    role: a.role,
    template: a.template,
    instructions: a.instructions,
    model: a.model ?? "",
    temperature: a.temperature,
    max_steps: a.max_steps,
    tools: a.tools,
    allowed_workflows: a.allowed_workflows,
    collection_ids: a.collections.map((c) => c.id),
    enabled: a.enabled,
  };
}

const RISK_TONE = { read: "neutral", write: "accent", external: "warn" } as const;

export function AgentForm({ value, onChange, isNew }: { value: AgentFormValue; onChange: (v: AgentFormValue) => void; isNew: boolean }) {
  const tools = useQuery({ queryKey: ["agents", "tools"], queryFn: () => api<Tool[]>("/agents/tools") });
  const templates = useQuery({ queryKey: ["agents", "templates"], queryFn: () => api<Template[]>("/agents/templates") });
  const workflows = useQuery({ queryKey: ["workflows"], queryFn: () => api<Workflow[]>("/workflows") });
  const collections = useQuery({ queryKey: ["knowledge", "collections"], queryFn: () => api<{ id: string; name: string }[]>("/knowledge/collections") });
  const [touchedSlug, setTouchedSlug] = useState(!isNew);
  const set = <K extends keyof AgentFormValue>(k: K, v: AgentFormValue[K]) => onChange({ ...value, [k]: v });
  const toggle = (list: string[], item: string) => (list.includes(item) ? list.filter((x) => x !== item) : [...list, item]);

  const available = (tools.data ?? []).filter((t) => !t.templates || t.templates.includes(value.template));
  const byCategory = available.reduce<Record<string, Tool[]>>((acc, t) => ((acc[t.category] ??= []).push(t), acc), {});
  const usesTools = !["document", "orchestrator"].includes(value.template);

  return (
    <div className="space-y-5">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Name">
          <Input
            value={value.name}
            onChange={(e) => {
              const name = e.target.value;
              onChange({ ...value, name, slug: touchedSlug ? value.slug : name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") });
            }}
            required
          />
        </Field>
        <Field label="Identifier" hint="Lowercase letters, numbers and dashes.">
          <Input
            value={value.slug}
            disabled={!isNew}
            onChange={(e) => {
              setTouchedSlug(true);
              set("slug", e.target.value);
            }}
            pattern="[a-z0-9][a-z0-9\-]{1,78}"
            required
          />
        </Field>
        {isNew && (
          <Field label="Template" hint={templates.data?.find((t) => t.key === value.template)?.graph}>
            <Select
              value={value.template}
              onChange={(e) => {
                const tpl = templates.data?.find((t) => t.key === e.target.value);
                onChange({ ...value, template: e.target.value, tools: tpl?.default_tools ?? [] });
              }}
            >
              {templates.data
                ?.filter((t) => ["custom", "operations", "reporting", "email"].includes(t.key))
                .map((t) => (
                  <option key={t.key} value={t.key}>
                    {t.label}
                  </option>
                ))}
            </Select>
          </Field>
        )}
        <Field label="Role">
          <Input value={value.role} onChange={(e) => set("role", e.target.value)} placeholder="e.g. Triage supplier communications" />
        </Field>
        <Field label="Description" className="sm:col-span-2">
          <Input value={value.description} onChange={(e) => set("description", e.target.value)} />
        </Field>
        <Field label="Instructions" className="sm:col-span-2" hint="Added to the platform guardrails. Agents can never bypass permissions or approval rules, whatever the instructions say.">
          <Textarea value={value.instructions} onChange={(e) => set("instructions", e.target.value)} rows={6} />
        </Field>
        <Field label="Model" hint="Leave empty to use the provider default (Integrations).">
          <Input value={value.model} onChange={(e) => set("model", e.target.value)} placeholder="Provider default" />
        </Field>
        <div className="grid grid-cols-2 gap-4">
          <Field label="Temperature">
            <Input type="number" step="0.1" min={0} max={2} value={value.temperature} onChange={(e) => set("temperature", Number(e.target.value))} />
          </Field>
          <Field label="Max steps" hint="Loop limit">
            <Input type="number" min={1} max={25} value={value.max_steps} onChange={(e) => set("max_steps", Number(e.target.value))} />
          </Field>
        </div>
      </div>

      {usesTools && (
        <div>
          <h4 className="mb-1 text-[13px] font-medium">Tools & capabilities</h4>
          <p className="mb-2 text-xs text-muted">Tools run through permission checks; external actions may require human approval according to the approval rules.</p>
          <div className="grid gap-x-4 sm:grid-cols-2">
            {Object.entries(byCategory).map(([category, list]) => (
              <div key={category} className="mb-2">
                <div className="px-2 pt-2 text-[11px] font-medium uppercase tracking-wider text-subtle">{titleCase(category)}</div>
                {list.map((t) => (
                  <Checkbox
                    key={t.name}
                    checked={value.tools.includes(t.name)}
                    onChange={() => set("tools", toggle(value.tools, t.name))}
                    label={
                      <span className="flex items-center gap-2">
                        <span className="font-mono text-[12.5px]">{t.name}</span>
                        <Badge tone={RISK_TONE[t.risk as keyof typeof RISK_TONE] ?? "neutral"}>{t.risk}</Badge>
                        {t.action_type && <Badge tone="warn">approval rules</Badge>}
                      </span>
                    }
                    description={t.description}
                  />
                ))}
              </div>
            ))}
          </div>
        </div>
      )}

      {value.tools.includes("trigger_workflow") && (
        <div>
          <h4 className="mb-1 text-[13px] font-medium">Permitted workflows</h4>
          <p className="mb-2 text-xs text-muted">The agent can only trigger workflows selected here.</p>
          {!workflows.data?.length && <p className="text-xs text-muted">No workflows synced from n8n yet.</p>}
          <div className="grid sm:grid-cols-2">
            {workflows.data?.map((w) => {
              const key = w.key ?? w.n8n_workflow_id;
              return <Checkbox key={w.id} checked={value.allowed_workflows.includes(key)} onChange={() => set("allowed_workflows", toggle(value.allowed_workflows, key))} label={w.name} description={`${titleCase(w.risk_level)} risk${w.active ? "" : " · inactive"}`} />;
            })}
          </div>
        </div>
      )}

      <div>
        <h4 className="mb-1 text-[13px] font-medium">Knowledge sources</h4>
        <p className="mb-2 text-xs text-muted">The agent can retrieve only from the collections selected here.</p>
        {!collections.data?.length && <p className="text-xs text-muted">No knowledge collections yet.</p>}
        <div className="grid sm:grid-cols-2">
          {collections.data?.map((c) => (
            <Checkbox key={c.id} checked={value.collection_ids.includes(c.id)} onChange={() => set("collection_ids", toggle(value.collection_ids, c.id))} label={c.name} />
          ))}
        </div>
      </div>
    </div>
  );
}
