from fastapi import APIRouter

from app.api.routes import agents, approvals, auth, emails, hooks, integrations, knowledge, runs, users, workflows

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(agents.router)
api_router.include_router(runs.router)
api_router.include_router(knowledge.router)
api_router.include_router(approvals.router)
api_router.include_router(integrations.router)
api_router.include_router(workflows.router)
api_router.include_router(emails.router)
api_router.include_router(hooks.router)
