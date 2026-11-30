"""Agent templates and the four built-in system agents."""

TEMPLATES = {
    "email": {
        "label": "Email & Communication",
        "description": "Analyses incoming email (structured classification + entity extraction), stores the result, then takes permitted actions: drafts replies, creates tasks, sends email and triggers workflows.",
        "graph": "analyze → persist → act (tool loop) → finalize",
        "default_tools": ["search_knowledge_base", "save_email_draft", "send_email", "create_task", "create_notification", "search_emails", "list_workflows", "trigger_workflow"],
    },
    "document": {
        "label": "Document Intelligence",
        "description": "Classifies documents, extracts structured fields with a type-specific schema, validates them and routes for review.",
        "graph": "classify → extract → validate → persist",
        "default_tools": ["search_knowledge_base"],
    },
    "reporting": {
        "label": "Business Reporting",
        "description": "Queries authorized business metrics, identifies trends and writes grounded reports with recommendations.",
        "graph": "agent ⇄ tools → compose report",
        "default_tools": ["list_metrics", "query_business_metrics", "list_datasets", "query_dataset", "search_knowledge_base", "search_documents", "search_emails"],
    },
    "operations": {
        "label": "Operations",
        "description": "Coordinates operational work: identifies required actions, manages tasks, triggers permitted workflows and delegates to other agents.",
        "graph": "agent ⇄ tools → finalize",
        "default_tools": ["list_tasks", "create_task", "update_task", "create_notification", "list_workflows", "trigger_workflow", "query_business_metrics", "list_metrics", "search_knowledge_base", "delegate_to_agent", "search_emails", "get_document"],
    },
    "custom": {
        "label": "Custom",
        "description": "General tool-using agent configured entirely by its instructions and tools.",
        "graph": "agent ⇄ tools → finalize",
        "default_tools": ["search_knowledge_base"],
    },
    "orchestrator": {
        "label": "Orchestrator",
        "description": "Plans multi-capability tasks, routes sub-tasks to the right agents and synthesizes their results.",
        "graph": "plan → delegate* → synthesize",
        "default_tools": [],
    },
}

SYSTEM_AGENTS = [
    {
        "slug": "email-agent",
        "name": "Email & Communication Agent",
        "template": "email",
        "role": "Triage and respond to incoming business email",
        "description": "Understands incoming emails, classifies requests, extracts information, drafts responses and triggers relevant workflows.",
        "instructions": (
            "Classify each email accurately and extract concrete entities (people, companies, amounts, dates, order/invoice numbers).\n"
            "If a response is needed, draft a professional, concise reply with save_email_draft. Only use send_email when the reply is "
            "clearly appropriate and factual; external recipients will go through human approval.\n"
            "Create a task for any follow-up a human must do. Never promise refunds, discounts, deadlines or commitments that are not "
            "supported by the knowledge base."
        ),
        "allowed_workflows": [],
        "max_steps": 8,
    },
    {
        "slug": "document-agent",
        "name": "Document Intelligence Agent",
        "template": "document",
        "role": "Extract and validate structured data from business documents",
        "description": "Processes uploaded invoices, contracts, receipts and PDFs; extracts structured information, identifies missing fields and validates data.",
        "instructions": "Extract values exactly as written in the document. Use null for anything not present — never guess. Normalize dates to YYYY-MM-DD and currencies to ISO codes.",
        "allowed_workflows": [],
        "max_steps": 6,
    },
    {
        "slug": "reporting-agent",
        "name": "Business Reporting Agent",
        "template": "reporting",
        "role": "Analyse operational data and produce business reports",
        "description": "Analyses operational data, identifies trends, generates summaries and produces business reports with recommendations.",
        "instructions": (
            "Base every statement on metrics returned by tools. Compare with the previous period when useful. If sample sizes are small, "
            "say so. Clearly separate observations (facts) from recommendations (opinions). Never fabricate numbers or forecasts."
        ),
        "allowed_workflows": [],
        "max_steps": 8,
    },
    {
        "slug": "operations-agent",
        "name": "Operations Agent",
        "template": "operations",
        "role": "Coordinate operational tasks and automation",
        "description": "Coordinates operational tasks, identifies required actions, interacts with permitted tools and triggers appropriate workflows.",
        "instructions": (
            "Work out what needs to happen, check existing tasks to avoid duplicates, create clear tasks with priorities, and trigger only "
            "workflows you are permitted to use. Delegate specialised work (document questions, reporting) to the relevant agent."
        ),
        "allowed_workflows": ["nexus-business-report", "nexus-event-alert"],
        "max_steps": 10,
    },
    {
        "slug": "orchestrator",
        "name": "Orchestrator",
        "template": "orchestrator",
        "role": "Coordinate agents for tasks that need several capabilities",
        "description": "Routes complex requests to the right specialist agents and synthesizes their results.",
        "instructions": "Use the fewest agents necessary. Give each agent a self-contained task.",
        "allowed_workflows": [],
        "max_steps": 4,
    },
]
