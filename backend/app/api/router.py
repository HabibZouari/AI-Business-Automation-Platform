from fastapi import APIRouter

from app.api.routes import (
    agents,
    analytics,
    approvals,
    auth,
    dashboard,
    documents,
    emails,
    hooks,
    integrations,
    knowledge,
    runs,
    system,
    users,
    workflows,
    ws,
)

api_router = APIRouter()
for module in (auth, users, dashboard, agents, runs, knowledge, approvals, integrations, workflows, emails, documents, analytics, system, hooks, ws):
    api_router.include_router(module.router)
