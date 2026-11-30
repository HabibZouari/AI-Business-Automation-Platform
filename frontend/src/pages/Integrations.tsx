import { useQuery } from "@tanstack/react-query";
import { Bot, Lock, Mail, Plug, Webhook, Workflow } from "lucide-react";
import { useEffect, useState } from "react";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Field, Input, Select, Switch, Textarea } from "@/components/ui/form";
import { Callout, ErrorState, LoadingBlock, PageHeader } from "@/components/ui/misc";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useAction } from "@/lib/hooks";
import type { Integration } from "@/lib/types";
import { cn, fmtRelative, titleCase } from "@/lib/utils";

const ICONS: Record<string, typeof Bot> = { openai: Bot, n8n: Workflow, smtp: Mail, webhook: Webhook };

const FIELD_META: Record<string, { label: string; hint?: string; type?: string; options?: { value: string; label: string }[]; list?: boolean }> = {
  provider: { label: "Provider", options: [{ value: "openai", label: "OpenAI" }, { value: "openai_compatible", label: "OpenAI-compatible (Ollama, vLLM, LM Studio, gateway)" }] },
  base_url: { label: "Base URL", hint: "For OpenAI leave empty. Ollama on the Docker host: http://host.docker.internal:11434/v1 · n8n: http://n8n:5678" },
  default_model: { label: "Default chat model", hint: "e.g. gpt-4o-mini, llama3.2" },
  embedding_model: { label: "Embedding model", hint: "e.g. text-embedding-3-small, nomic-embed-text" },
  embedding_base_url: { label: "Embedding base URL (optional)", hint: "Separate endpoint for embeddings, e.g. local Ollama http://host.docker.internal:11434/v1 while chat uses a hosted provider. Empty = same as Base URL." },
  webhook_base_url: { label: "Webhook base URL", hint: "Where Nexus calls n8n webhooks (inside Docker: http://n8n:5678)" },
  editor_url: { label: "Editor URL", hint: "Browser URL of the n8n editor (for links)" },
  host: { label: "SMTP host" },
  port: { label: "Port", type: "number" },
  username: { label: "Username" },
  from_address: { label: "From address" },
  use_tls: { label: "Use STARTTLS", type: "bool" },
  outbound_urls: { label: "Outbound URLs", hint: "One per line. Each Nexus event is POSTed with an X-Nexus-Signature HMAC header.", list: true },
  events: { label: "Events to send", hint: "One event type per line; empty = all events.", list: true },
  api_key: { label: "API key" },
  password: { label: "Password" },
  signing_secret: { label: "Signing secret" },
};

export function IntegrationsPage() {
  const integrations = useQuery({ queryKey: ["integrations"], queryFn: () => api<Integration[]>("/integrations") });
  return (
    <>
      <PageHeader title="Integrations" description="Connect external services. Credentials are encrypted at rest and never sent back to the browser — fields only show whether a secret is stored." />
      {integrations.isError && <Card><ErrorState error={integrations.error} /></Card>}
      {integrations.isLoading && <Card><LoadingBlock /></Card>}
      <div className="grid gap-4 xl:grid-cols-2">
        {integrations.data?.map((i) => <IntegrationCard key={i.kind} integration={i} />)}
      </div>
      <Card className="mt-4">
        <CardHeader title="Other services" description="Extend Nexus with more integrations" />
        <CardBody className="text-[13px] text-muted">
          <p className="flex items-start gap-2">
            <Plug className="mt-0.5 h-4 w-4 shrink-0" />
            Any service n8n supports (CRMs, ERPs, Slack, Google Workspace, databases…) can be connected by building a workflow in n8n with a webhook trigger: it then appears under Workflows, can be triggered by agents (when permitted), events and schedules, and is monitored here.
          </p>
        </CardBody>
      </Card>
    </>
  );
}

function IntegrationCard({ integration }: { integration: Integration }) {
  const { can } = useAuth();
  const admin = can("admin");
  const Icon = ICONS[integration.kind] ?? Plug;
  const [config, setConfig] = useState<Record<string, any>>(integration.config);
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [enabled, setEnabled] = useState(integration.enabled);
  const [testResult, setTestResult] = useState<{ success: boolean; message: string } | null>(null);
  const [showLogs, setShowLogs] = useState(false);
  useEffect(() => {
    setConfig(integration.config);
    setEnabled(integration.enabled);
  }, [integration]);
  const logs = useQuery({
    queryKey: ["integrations", integration.kind, "logs"],
    queryFn: () => api<{ id: string; created_at: string; action: string; success: boolean; message: string; duration_ms: number | null }[]>(`/integrations/${integration.kind}/logs`, { query: { limit: 20 } }),
    enabled: showLogs && admin,
  });
  const save = useAction(
    () => {
      const body: Record<string, any> = { config, enabled, secrets: Object.fromEntries(Object.entries(secrets).filter(([, v]) => v !== undefined)) };
      return api(`/integrations/${integration.kind}`, { method: "PUT", body });
    },
    { success: `${integration.name} saved`, invalidate: [["integrations"], ["connection"]], onSuccess: () => setSecrets({}) },
  );
  const test = useAction(() => api<{ success: boolean; message: string }>(`/integrations/${integration.kind}/test`, { method: "POST" }), {
    invalidate: [["integrations"], ["integrations", integration.kind, "logs"]],
    onSuccess: setTestResult,
  });
  const secretNames = Object.keys(integration.secrets).map((k) => k.replace(/^has_/, ""));

  return (
    <Card>
      <CardHeader
        title={
          <span className="flex items-center gap-2">
            <Icon className="h-4 w-4 text-muted" /> {integration.name}
          </span>
        }
        description={integration.description}
        actions={<StatusBadge status={integration.status === "unknown" ? "unconfigured" : integration.status} label={integration.status === "unknown" ? "Not tested" : undefined} />}
      />
      <CardBody className="space-y-4">
        <fieldset disabled={!admin} className="grid gap-3 sm:grid-cols-2">
          {Object.keys(integration.config).map((key) => {
            const meta = FIELD_META[key] ?? { label: titleCase(key) };
            const value = config[key];
            if (meta.type === "bool")
              return (
                <label key={key} className="flex items-center gap-2 self-end pb-2 text-[13px]">
                  <Switch checked={!!value} onCheckedChange={(v) => setConfig({ ...config, [key]: v })} label={meta.label} /> {meta.label}
                </label>
              );
            if (meta.options)
              return (
                <Field key={key} label={meta.label} className="sm:col-span-2">
                  <Select value={value ?? ""} onChange={(e) => setConfig({ ...config, [key]: e.target.value })}>
                    {meta.options.map((o) => (
                      <option key={o.value} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </Select>
                </Field>
              );
            if (meta.list)
              return (
                <Field key={key} label={meta.label} hint={meta.hint} className="sm:col-span-2">
                  <Textarea rows={3} value={(value ?? []).join("\n")} onChange={(e) => setConfig({ ...config, [key]: e.target.value.split("\n").map((s) => s.trim()).filter(Boolean) })} className="font-mono text-xs" />
                </Field>
              );
            return (
              <Field key={key} label={meta.label} hint={meta.hint} className={cn(key.includes("url") && "sm:col-span-2")}>
                <Input type={meta.type ?? "text"} value={value ?? ""} onChange={(e) => setConfig({ ...config, [key]: meta.type === "number" ? Number(e.target.value) : e.target.value })} />
              </Field>
            );
          })}
          {secretNames.map((name) => {
            const stored = integration.secrets[`has_${name}`];
            const source = integration.secret_sources[name];
            return (
              <Field
                key={name}
                label={FIELD_META[name]?.label ?? titleCase(name)}
                className="sm:col-span-2"
                hint={
                  stored ? (
                    <span className="flex items-center gap-1.5">
                      <Lock className="h-3 w-3" /> Stored ({source === "environment" ? "from environment" : "encrypted in database"}). Leave empty to keep it.
                      {source === "database" && (
                        <button type="button" className="text-bad hover:underline" onClick={() => setSecrets({ ...secrets, [name]: "" })}>
                          Remove
                        </button>
                      )}
                      {secrets[name] === "" && <Badge tone="bad">will be removed</Badge>}
                    </span>
                  ) : (
                    "Not set"
                  )
                }
              >
                <Input type="password" autoComplete="off" value={secrets[name] ?? ""} placeholder={stored ? "••••••••••••" : ""} onChange={(e) => setSecrets({ ...secrets, [name]: e.target.value })} />
              </Field>
            );
          })}
          <label className="flex items-center gap-2 text-[13px]">
            <Switch checked={enabled} onCheckedChange={setEnabled} label="Enabled" /> Enabled
          </label>
        </fieldset>
        {testResult && (
          <Callout tone={testResult.success ? "good" : "bad"} title={testResult.success ? "Connection successful" : "Connection failed"}>
            {testResult.message}
          </Callout>
        )}
        {!testResult && integration.last_error && <Callout tone="bad" title="Last check failed">{integration.last_error}</Callout>}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
          <span className="text-xs text-muted">{integration.last_checked_at ? `Last checked ${fmtRelative(integration.last_checked_at)}` : "Never checked"}</span>
          {admin && (
            <div className="flex gap-2">
              <Button size="sm" variant="ghost" onClick={() => setShowLogs(!showLogs)}>
                {showLogs ? "Hide logs" : "Logs"}
              </Button>
              <Button size="sm" onClick={() => test.mutate()} loading={test.isPending}>
                Test connection
              </Button>
              <Button size="sm" variant="primary" onClick={() => save.mutate()} loading={save.isPending}>
                Save
              </Button>
            </div>
          )}
        </div>
        {showLogs && (
          <div className="max-h-64 overflow-y-auto rounded-lg border border-border">
            {!logs.data?.length && <p className="p-3 text-xs text-muted">No log entries.</p>}
            {logs.data?.map((l) => (
              <div key={l.id} className="flex gap-3 border-b border-border px-3 py-2 text-xs last:border-0">
                <span className={cn("mt-1 h-1.5 w-1.5 shrink-0 rounded-full", l.success ? "bg-good" : "bg-bad")} />
                <span className="w-24 shrink-0 text-muted">{fmtRelative(l.created_at)}</span>
                <span className="w-36 shrink-0 font-mono">{l.action}</span>
                <span className="min-w-0 break-words text-muted">{l.message}</span>
              </div>
            ))}
          </div>
        )}
      </CardBody>
    </Card>
  );
}
