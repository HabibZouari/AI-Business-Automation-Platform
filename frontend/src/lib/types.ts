export type User = {
  id: string;
  email: string;
  full_name: string;
  role: "viewer" | "operator" | "manager" | "admin";
  is_active: boolean;
  created_at: string;
  last_login_at?: string | null;
};

export type Page<T> = { items: T[]; total: number; limit: number; offset: number; counts?: Record<string, number> };

export type Agent = {
  id: string;
  slug: string;
  name: string;
  description: string;
  role: string;
  template: string;
  instructions: string;
  model: string | null;
  temperature: number;
  tools: string[];
  allowed_workflows: string[];
  max_steps: number;
  enabled: boolean;
  is_system: boolean;
  collections: { id: string; name: string }[];
  created_at: string;
  updated_at: string;
  stats: { runs_total: number; runs_completed: number; runs_failed: number; runs_awaiting_approval: number; last_run_at: string | null; tokens_total: number };
};

export type Tool = { name: string; description: string; risk: string; category: string; action_type: string | null; templates: string[] | null };
export type Template = { key: string; label: string; description: string; graph: string; default_tools: string[] };

export type Run = {
  id: string;
  agent_id: string;
  agent_name: string;
  agent_slug: string;
  status: string;
  trigger: string;
  input: Record<string, unknown>;
  output: Record<string, any> | null;
  error: string | null;
  steps_count: number;
  llm_calls: number;
  input_tokens: number;
  output_tokens: number;
  model: string | null;
  parent_run_id: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  attempts: number;
};

export type Step = {
  id: string;
  seq: number;
  created_at: string;
  type: string;
  name: string;
  tool_call_id: string | null;
  input: Record<string, any> | null;
  output: Record<string, any> | null;
  status: string;
  duration_ms: number | null;
};

export type RunDetail = Run & {
  steps: Step[];
  approvals: { id: string; title: string; status: string; action_type: string; created_at: string }[];
  children: { id: string; status: string; agent_name: string }[];
};

export type Workflow = {
  id: string;
  n8n_workflow_id: string;
  key: string | null;
  name: string;
  description: string;
  active: boolean;
  archived: boolean;
  tags: string[];
  trigger_types: string[];
  webhook_path: string | null;
  risk_level: string;
  node_count: number;
  synced_at: string | null;
  stats: { executions?: number; success?: number; failed?: number; last_execution_at?: string | null };
};

export type Execution = {
  id: string;
  workflow_id: string | null;
  workflow_name: string | null;
  n8n_workflow_id: string | null;
  n8n_execution_id: string | null;
  status: string;
  mode: string | null;
  source: string;
  input: Record<string, unknown>;
  result: Record<string, unknown> | null;
  error: string | null;
  error_node: string | null;
  started_at: string | null;
  finished_at: string | null;
  duration_seconds: number | null;
  agent_run_id: string | null;
  retry_of_id: string | null;
  n8n_url?: string;
};

export type Approval = {
  id: string;
  action_type: string;
  title: string;
  summary: string;
  reasoning: string;
  payload: Record<string, any>;
  source_refs: { type: string; id: string; label: string }[];
  risk_level: string;
  status: string;
  required_role: string;
  agent_run_id: string | null;
  document_id: string | null;
  requested_by: string;
  decided_by: { id: string; name: string; email: string } | null;
  decided_at: string | null;
  decision_note: string | null;
  expires_at: string | null;
  execution_status: string | null;
  execution_result: Record<string, unknown> | null;
  created_at: string;
  run?: { id: string; status: string; agent: string; input: Record<string, unknown> };
  rule?: { id: string; name: string; description: string } | null;
};

export type ApprovalRule = {
  id: string;
  name: string;
  description: string;
  action_type: string;
  conditions: { field: string; op: string; value: unknown }[];
  required_role: string;
  enabled: boolean;
  priority: number;
  expires_hours: number;
};

export type Email = {
  id: string;
  from_address: string;
  from_name: string | null;
  to_address: string | null;
  subject: string;
  received_at: string;
  status: string;
  category: string | null;
  priority: string | null;
  sentiment: string | null;
  summary: string | null;
  requires_response: boolean | null;
  confidence: number | null;
  agent_run_id: string | null;
  source: string;
  has_draft: boolean;
  body?: string;
  message_id?: string | null;
  entities?: { items?: { type: string; value: string }[]; suggested_actions?: string[]; possible_prompt_injection?: boolean };
  suggested_reply?: string | null;
  tasks?: { id: string; title: string; status: string; priority: string }[];
  run?: { id: string; status: string; error: string | null; verified_actions: VerifiedAction[] } | null;
  approvals?: { id: string; title: string; status: string }[];
};

export type VerifiedAction = { tool: string; status: string; result: Record<string, unknown> | null; error: string | null };

export type DocumentItem = {
  id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  status: string;
  doc_type: string | null;
  classification_confidence: number | null;
  issue_count: number;
  has_errors: boolean;
  ocr_used: boolean;
  page_count: number | null;
  processing_error: string | null;
  created_at: string;
  processed_at: string | null;
  processing_ms: number | null;
  total: number | null;
  currency: string | null;
  extracted_data?: Record<string, any>;
  validation_issues?: { field: string; severity: string; message: string }[];
  text_excerpt?: string;
  agent_run_id?: string | null;
  review_note?: string | null;
  approvals?: { id: string; title: string; status: string; created_at: string; decision_note: string | null }[];
  run?: { id: string; status: string; error: string | null } | null;
  snippet?: string;
};

export type Metric = {
  metric: string;
  label: string;
  unit: string;
  kind: string;
  description: string;
  value: number | null;
  breakdown?: Record<string, any>;
  note?: string;
  estimate?: boolean;
  previous?: number | null;
  change_pct?: number | null;
  sample_size?: number;
};

export type KPIValue = {
  id: string;
  name: string;
  description: string;
  source: string;
  metric: string | null;
  dataset_id: string | null;
  column: string | null;
  aggregation: string;
  unit: string;
  target: number | null;
  direction: string;
  value: number | null;
  previous: number | null;
  change_pct: number | null;
  on_target: boolean | null;
  series: { date: string; value: number | null }[];
  error?: string;
};

export type Notification = { id: string; title: string; body: string; severity: string; link: string | null; source: string; read: boolean; created_at: string };

export type Task = {
  id: string;
  title: string;
  description: string;
  status: string;
  priority: string;
  due_date: string | null;
  source: string;
  agent_run_id: string | null;
  email_id: string | null;
  assignee: { id: string; name: string } | null;
  created_at: string;
  completed_at: string | null;
};

export type Integration = {
  kind: string;
  name: string;
  description: string;
  enabled: boolean;
  status: string;
  config: Record<string, any>;
  secrets: Record<string, boolean>;
  secret_sources: Record<string, string | null>;
  last_checked_at: string | null;
  last_error: string | null;
};
